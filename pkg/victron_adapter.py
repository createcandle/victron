"""
Victron Energy addon for the Candle Controller.

Listens to the Bluetooth "Instant Readout" advertisements of a single Victron
solar charger (for example a SmartSolar MPPT 100/20) and turns them into a
thing with read-only properties.

Adapter
- Device (1x, only created once a valid MAC address and key are set)
- - Properties (read-only values from the charger, plus a battery estimate)
"""

import os
import sys
sys.path.append(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'lib'))

import asyncio
import functools
import threading
import time

from gateway_addon import Database, Adapter, Device, Property

from .victron_decoder import (
    VICTRON_COMPANY_ID,
    READOUT_TYPE_SOLAR_CHARGER,
    KeyMismatchError,
    decode_solar_charger,
    is_instant_readout,
    normalize_key,
    normalize_mac,
    readout_type,
)
from .sampler import Sampler, DEFAULT_UPDATE_INTERVAL, parse_update_interval
from .battery_estimate import CHEMISTRIES, DEFAULT_CHEMISTRY, estimate_percentage, parse_nominal_voltage


ADDON_ID = 'victron'
THING_ID = 'victron-solar-charger'

print = functools.partial(print, flush=True)

# If no advertisement was received for this many seconds, the thing is shown as disconnected.
STALE_AFTER_SECONDS = 60

# How long to wait before trying to start Bluetooth scanning again after a failure.
SCAN_RETRY_SECONDS = 30


class VictronAdapter(Adapter):
    """Adapter that creates one thing for one Victron solar charger."""

    def __init__(self, verbose=False):
        self.addon_name = ADDON_ID
        self.DEBUG = False
        self.name = self.__class__.__name__  # the controller needs this before Adapter.__init__ runs
        Adapter.__init__(self, self.addon_name, self.addon_name, verbose=verbose)

        # Settings (filled in by add_from_config)
        self.mac = None
        self.key = None
        self.chemistry = DEFAULT_CHEMISTRY
        self.nominal_voltage = 12
        self.update_interval = parse_update_interval(DEFAULT_UPDATE_INTERVAL)
        self.smoothing = True

        self.running = True
        self.last_seen = 0
        self.warned_about_key = False
        self.warned_about_type = False
        self.connected = False

        self.add_from_config()

        self.sampler = Sampler(self.update_interval, self.smoothing, self.update_values)

        if not self.mac or not self.key:
            # Nothing to do until the user fills in the settings. The addon is restarted automatically when they do.
            return

        try:
            self.device = VictronDevice(self)
            self.handle_device_added(self.device)
            self.device.connected_notify(False)
        except Exception as ex:
            print("Error creating the Victron thing: " + str(ex))
            return

        self.scan_thread = threading.Thread(target=self.run_scanner, daemon=True)
        self.scan_thread.start()

        self.watchdog_thread = threading.Thread(target=self.watchdog, daemon=True)
        self.watchdog_thread.start()


    def add_from_config(self):
        """Read the addon settings from the controller."""
        try:
            database = Database(self.addon_name)
            if not database.open():
                print("Error. Could not open settings database")
                return
            config = database.load_config()
            database.close()
        except Exception as ex:
            print("Error. Failed to open settings database: " + str(ex) + ". Closing proxy.")
            self.close_proxy()  # the controller restarts the addon, hopefully the database is no longer locked then
            return

        if not config:
            print("Warning, no config.")
            return

        self.DEBUG = bool(config.get('Debugging', False))

        raw_mac = str(config.get('Bluetooth MAC address', '') or '').strip()
        raw_key = str(config.get('Encryption key', '') or '').strip()

        self.mac = normalize_mac(raw_mac)
        self.key = normalize_key(raw_key)

        chemistry = config.get('Battery chemistry', DEFAULT_CHEMISTRY)
        if chemistry in CHEMISTRIES:
            self.chemistry = chemistry
        self.nominal_voltage = parse_nominal_voltage(config.get('Battery voltage', '12V'))
        self.update_interval = parse_update_interval(config.get('Update interval', DEFAULT_UPDATE_INTERVAL))
        self.smoothing = not bool(config.get('Disable smoothing', False))

        problems = []
        if raw_mac and not self.mac:
            problems.append("the Bluetooth MAC address does not look valid (expected something like AA:BB:CC:DD:EE:FF)")
        if raw_key and not self.key:
            problems.append("the encryption key does not look valid (expected 32 characters, 0-9 and a-f)")
        if not raw_mac or not raw_key:
            problems.append("please enter the Bluetooth MAC address and encryption key of your Victron device in the addon settings")

        if problems:
            message = "Victron: " + "; ".join(problems) + "."
            print(message)
            try:
                self.send_error(message)
            except Exception:
                pass

        if self.DEBUG:
            # Never print the key itself
            print("Victron settings: mac=" + str(self.mac) + ", key set=" + str(self.key is not None) +
                  ", chemistry=" + str(self.chemistry) + ", nominal voltage=" + str(self.nominal_voltage) +
                  ", update interval=" + str(self.update_interval) + "s, smoothing=" + str(self.smoothing))


    #
    #  BLUETOOTH
    #

    def run_scanner(self):
        """Runs in its own thread: keeps a Bluetooth scanner going, restarting it if it fails."""
        while self.running:
            try:
                asyncio.run(self.scan())
            except Exception as ex:
                print("Victron: Bluetooth scanning failed: " + str(ex) + ". Retrying in " + str(SCAN_RETRY_SECONDS) + " seconds.")
            if self.running:
                time.sleep(SCAN_RETRY_SECONDS)


    async def scan(self):
        from bleak import BleakScanner  # imported here so a missing library doesn't stop the addon from loading

        scanner = BleakScanner(detection_callback=self.on_advertisement)
        await scanner.start()
        if self.DEBUG:
            print("Victron: listening for Bluetooth advertisements from " + str(self.mac))
        try:
            while self.running:
                await asyncio.sleep(1)
        finally:
            await scanner.stop()


    def on_advertisement(self, ble_device, advertisement_data):
        try:
            if str(ble_device.address).upper() != self.mac:
                return

            data = advertisement_data.manufacturer_data.get(VICTRON_COMPANY_ID)
            if not is_instant_readout(data):
                return

            if readout_type(data) != READOUT_TYPE_SOLAR_CHARGER:
                if not self.warned_about_type:
                    self.warned_about_type = True
                    print("Victron: this device is not a solar charger (readout type " + str(readout_type(data)) +
                          "). This addon currently only supports solar chargers.")
                return

            try:
                values = decode_solar_charger(data, self.key)
            except KeyMismatchError:
                if not self.warned_about_key:
                    self.warned_about_key = True
                    message = "Victron: the device was found, but the encryption key does not match. Please check the key in the addon settings."
                    print(message)
                    try:
                        self.send_error(message)
                    except Exception:
                        pass
                return

            self.last_seen = time.time()
            self.set_connected(True)
            if self.DEBUG:
                print("Victron received: " + str(values))
            self.sampler.add(values, time.monotonic())

        except Exception as ex:
            print("Victron: error handling advertisement: " + str(ex))


    def update_values(self, values):
        """Passes values on to the controller. Called by the sampler, at most once per update interval."""
        if self.DEBUG and self.update_interval > 0:
            print("Victron publishing: " + str(values))

        values = dict(values)
        values['battery'] = estimate_percentage(values.get('battery_voltage'), self.chemistry, self.nominal_voltage)

        for name, value in values.items():
            if value is None:
                continue
            prop = self.device.properties.get(name)
            if prop is not None:
                prop.set_cached_value_and_notify(value)


    def set_connected(self, connected):
        if connected != self.connected:
            self.connected = connected
            self.device.connected_notify(connected)


    def watchdog(self):
        """Publishes values once per update interval, and marks the thing as disconnected when the charger has not been heard from for a while."""
        while self.running:
            time.sleep(1)
            try:
                self.sampler.tick(time.monotonic())
            except Exception as ex:
                print("Victron: error publishing values: " + str(ex))
            if self.connected and time.time() - self.last_seen > STALE_AFTER_SECONDS:
                if self.DEBUG:
                    print("Victron: no data received for " + str(STALE_AFTER_SECONDS) + " seconds")
                self.set_connected(False)


    #
    #  CALLED BY THE CONTROLLER
    #

    def start_pairing(self, timeout):
        # The thing is created automatically, so there is nothing to pair.
        pass


    def cancel_pairing(self):
        pass


    def unload(self):
        self.running = False


    def remove_thing(self, device_id):
        try:
            obj = self.get_device(device_id)
            self.handle_device_removed(obj)
        except Exception:
            print("Could not remove thing from devices")


#
# DEVICE
#

class VictronDevice(Device):
    """A Victron solar charger."""

    def __init__(self, adapter):
        Device.__init__(self, adapter, THING_ID)
        self.adapter = adapter
        self.id = THING_ID
        self.name = 'Victron solar charger'
        self.title = 'Victron solar charger'
        self.description = 'Values read from a Victron solar charger over Bluetooth'
        self._type = ['MultiLevelSensor', 'EnergyMonitor']

        nominal = str(adapter.nominal_voltage) + "V " + adapter.chemistry

        self.add('battery', {
            '@type': 'LevelProperty',
            'title': 'Battery',
            'description': 'Rough estimate based on voltage only, for a ' + nominal + ' battery. Reads high while charging.',
            'type': 'integer',
            'unit': 'percent',
            'minimum': 0,
            'maximum': 100,
        })
        self.add('battery_voltage', {
            '@type': 'VoltageProperty',
            'title': 'Battery voltage',
            'type': 'number',
            'unit': 'volt',
            'multipleOf': 0.01,
        })
        self.add('battery_current', {
            '@type': 'CurrentProperty',
            'title': 'Battery current',
            'type': 'number',
            'unit': 'ampere',
            'multipleOf': 0.1,
        })
        self.add('pv_power', {
            '@type': 'InstantaneousPowerProperty',
            'title': 'Solar power',
            'type': 'integer',
            'unit': 'watt',
        })
        self.add('yield_today', {
            'title': 'Yield today',
            'type': 'number',
            'unit': 'kWh',
            'multipleOf': 0.01,
        })
        self.add('load_current', {
            '@type': 'CurrentProperty',
            'title': 'Load current',
            'type': 'number',
            'unit': 'ampere',
            'multipleOf': 0.1,
        })
        self.add('charge_state', {
            'title': 'Charge state',
            'type': 'string',
        })
        self.add('charging', {
            'title': 'Charging',
            'description': 'False when the charge state is Off, Low power or Fault, true otherwise',
            'type': 'boolean',
        })
        self.add('low_power', {
            'title': 'Low power',
            'description': 'True when the charge state is Low power',
            'type': 'boolean',
        })
        self.add('error', {
            'title': 'Error',
            'description': 'True when the charge state is Fault, or when the charger reports an error code',
            'type': 'boolean',
        })
        self.add('error_message', {
            'title': 'Error message',
            'type': 'string',
        })


    def add(self, name, description):
        description['readOnly'] = True
        self.properties[name] = VictronProperty(self, name, description)


#
# PROPERTY
#

class VictronProperty(Property):
    """A read-only value. The value is None until the first advertisement is received."""

    def __init__(self, device, name, description):
        Property.__init__(self, device, name, description)
        self.id = name
        self.title = description.get('title', name)
