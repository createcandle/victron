"""
Decoding of Victron "Instant Readout" Bluetooth advertisements.

Victron devices broadcast their live values as encrypted manufacturer data
(company ID 0x02E1). No pairing or connection is needed: we only listen.
The payload is AES-128-CTR encrypted with the device's "encryption key",
which can be found in the VictronConnect app under
Product info -> Instant readout via Bluetooth -> Show encryption data.

This file has no dependency on the Candle controller, so it can be tested
on its own.
"""

import re

try:
    from Crypto.Cipher import AES
    from Crypto.Util import Counter
except ImportError:  # pragma: no cover
    AES = None
    Counter = None


VICTRON_COMPANY_ID = 0x02E1

# Readout type (byte 4 of the advertisement) of solar chargers (MPPT).
READOUT_TYPE_SOLAR_CHARGER = 0x01


CHARGE_STATES = {
    0: 'Off',
    1: 'Low power',
    2: 'Fault',
    3: 'Bulk',
    4: 'Absorption',
    5: 'Float',
    6: 'Storage',
    7: 'Equalize (manual)',
    9: 'Inverting',
    11: 'Power supply',
    245: 'Starting up',
    246: 'Repeated absorption',
    247: 'Recondition',
    248: 'Battery safe',
    249: 'Active',
    252: 'External control',
}

# Most common MPPT error codes. See https://www.victronenergy.com/live/mppt-error-codes
CHARGER_ERRORS = {
    0: 'No error',
    1: 'Battery temperature too high',
    2: 'Battery voltage too high',
    3: 'Remote temperature sensor failure',
    4: 'Remote temperature sensor failure',
    5: 'Remote temperature sensor failure',
    6: 'Remote battery voltage sense failure',
    7: 'Remote battery voltage sense failure',
    8: 'Remote battery voltage sense failure',
    11: 'Battery high ripple voltage',
    14: 'Battery temperature too low',
    17: 'Charger temperature too high',
    18: 'Charger over current',
    19: 'Charger current reversed',
    20: 'Bulk time limit exceeded',
    21: 'Current sensor issue',
    26: 'Terminals overheated',
    28: 'Power stage issue',
    33: 'PV over-voltage',
    34: 'PV over-current',
    38: 'Input shutdown (battery over-voltage)',
    39: 'Input shutdown',
    65: 'Communication warning',
    66: 'Incompatible device',
    67: 'BMS connection lost',
    68: 'Network misconfigured',
    114: 'CPU temperature too high',
    116: 'Calibration data lost',
    119: 'Settings data lost',
}


class KeyMismatchError(Exception):
    """The advertisement was encrypted with a different key than the one configured."""


def normalize_mac(mac):
    """Return the MAC address as 'AA:BB:CC:DD:EE:FF', or None if it does not look like a MAC address."""
    if not isinstance(mac, str):
        return None
    cleaned = re.sub(r'[^0-9a-fA-F]', '', mac)
    if len(cleaned) != 12 or len(re.sub(r'[0-9a-fA-F:\-\s]', '', mac)) != 0:
        return None
    cleaned = cleaned.upper()
    return ':'.join(cleaned[i:i + 2] for i in range(0, 12, 2))


def normalize_key(key):
    """Return the key as 32 lowercase hex characters, or None if it is not a valid key."""
    if not isinstance(key, str):
        return None
    cleaned = re.sub(r'\s', '', key).lower()
    if re.fullmatch(r'[0-9a-f]{32}', cleaned):
        return cleaned
    return None


def _read_bits(data, start, count):
    """Read an unsigned little-endian bit field (LSB first) from a bytes object."""
    value = 0
    for i in range(count):
        bit_index = start + i
        bit = (data[bit_index >> 3] >> (bit_index & 7)) & 1
        value |= bit << i
    return value


def _signed(value, bits):
    return value - (1 << bits) if value & (1 << (bits - 1)) else value


def decrypt(data, key_hex):
    """
    Decrypt the manufacturer data of a Victron advertisement.

    data -- the bytes that follow the 0x02E1 company ID
    key_hex -- the 32 character hex encryption key
    """
    if AES is None:
        raise RuntimeError('pycryptodome is not installed')
    if len(data) < 9:
        raise ValueError('advertisement too short')

    key = bytes.fromhex(key_hex)
    iv = int.from_bytes(data[5:7], 'little')

    # The first encrypted byte is a copy of the first byte of the key, so we can detect a wrong key.
    if data[7] != key[0]:
        raise KeyMismatchError('the encryption key does not match this device')

    encrypted = data[8:]
    # pad to a 16 byte block, like the official implementation does
    padding = (16 - len(encrypted) % 16) % 16
    encrypted = encrypted + bytes([padding]) * padding

    ctr = Counter.new(128, initial_value=iv, little_endian=True)
    cipher = AES.new(key, AES.MODE_CTR, counter=ctr)
    return cipher.decrypt(encrypted)


def is_instant_readout(data):
    """Instant readout advertisements start with 0x10."""
    return bool(data) and len(data) >= 9 and data[0] == 0x10


def readout_type(data):
    return data[4]


def model_id(data):
    return int.from_bytes(data[2:4], 'little')


def decode_solar_charger(data, key_hex):
    """
    Decode a solar charger (MPPT) advertisement into a dictionary.
    Values that the device reports as "not available" are None.
    """
    d = decrypt(data, key_hex)

    charge_state = _read_bits(d, 0, 8)
    charger_error = _read_bits(d, 8, 8)
    battery_voltage = _signed(_read_bits(d, 16, 16), 16)   # 0.01 V
    battery_current = _signed(_read_bits(d, 32, 16), 16)   # 0.1 A
    yield_today = _read_bits(d, 48, 16)                     # 10 Wh (0.01 kWh)
    pv_power = _read_bits(d, 64, 16)                        # 1 W
    load_current = _read_bits(d, 80, 9)                     # 0.1 A

    return {
        # False for Off (0), Low power (1) and Fault (2), true for every other state
        'charging': None if charge_state == 0xFF else charge_state not in (0, 1, 2),
        'low_power': None if charge_state == 0xFF else charge_state == 1,
        # True when the charge state is Fault, or when the charger reports an error code
        'error': None if (charge_state == 0xFF and charger_error == 0xFF) else (charge_state == 2 or charger_error not in (0, 0xFF)),
        'charge_state': None if charge_state == 0xFF else CHARGE_STATES.get(charge_state, 'Unknown (' + str(charge_state) + ')'),
        'error_message': None if charger_error == 0xFF else CHARGER_ERRORS.get(charger_error, 'Error ' + str(charger_error)),
        'battery_voltage': None if battery_voltage == 0x7FFF else round(battery_voltage / 100, 2),
        'battery_current': None if battery_current == 0x7FFF else round(battery_current / 10, 1),
        'yield_today': None if yield_today == 0xFFFF else round(yield_today / 100, 2),  # kWh
        'pv_power': None if pv_power == 0xFFFF else pv_power,
        'load_current': None if load_current == 0x1FF else round(load_current / 10, 1),
    }
