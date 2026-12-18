# Victron Energy addon for Candle

A simple adapter addon for the Candle Controller that shows the live values of a Victron solar charger (tested target: SmartSolar MPPT 100/20) as a thing.

It uses Victron's Bluetooth "Instant Readout": the charger broadcasts its values in encrypted Bluetooth advertisements. The addon only listens, so there is no pairing, and the VictronConnect app can still connect to the charger at the same time.

The addon has no user interface of its own. Everything is set up in the addon's settings.

## Setup

1. In the VictronConnect app, open your charger, tap the cog icon, then the three dots, and choose **Product info**.
2. Make sure **Instant readout via Bluetooth** is enabled. Tap **Show** next to **Instant readout details** and copy the **MAC address** and the **encryption key** (32 characters).
3. In Candle, open the settings of this addon and fill in the MAC address and key. Choose your battery chemistry and the nominal voltage of your battery bank.
4. Save. The addon restarts, and a thing called "Victron solar charger" appears on the things page (click + if it isn't added automatically).

Bluetooth must be enabled on the Candle Controller.

## Properties

| Property | Unit |
|---|---|
| Battery | % (estimate, see below) |
| Battery voltage | V |
| Battery current | A |
| Solar power | W |
| Yield today | kWh |
| Load current | A |
| Charge state | text (Off, Bulk, Absorption, Float, ...) |
| Charging | yes/no: false when the charge state is Off, Low power or Fault, true otherwise |
| Low power | yes/no: true when the charge state is Low power |
| Error | yes/no: true when the charge state is Fault, or when the charger reports an error code |
| Error message | text (No error, or a description of the error) |

All properties are read-only.

### Update interval and smoothing

The charger sends new values about once a second. To keep data logs small, the **Update interval** setting (default: 1 minute) limits how often the thing is updated. During each interval the addon collects the incoming values, and at the end of it passes on their average. Voltage, currents and solar power are averaged. Charge state, error and yield today (a running total) always use the latest value. Check **Disable smoothing** to pass on the latest value instead of the average. With **Realtime**, every value is passed on as it arrives. The first values after the addon starts are always shown right away. If nothing has been received from the charger for 60 seconds, the thing is shown as disconnected.

### About the battery estimate

A solar charger does not know the real state of charge of the battery. The addon guesses it from the battery voltage, using a typical resting-voltage curve for the chosen chemistry. That is only accurate when the battery has rested for a while. While the charger is charging, the voltage is higher, so the estimate will read high (often 100%) during the day. Lithium batteries have a very flat voltage curve, so the estimate is even rougher for them. For a real state of charge you need a battery monitor such as a SmartShunt.

## Files

- `main.py` starts the addon.
- `pkg/victron_adapter.py` creates the thing and listens to Bluetooth (using `bleak`).
- `pkg/victron_decoder.py` decrypts and decodes the advertisements (using `pycryptodome`). It does not depend on Candle and can be tested on its own.
- `pkg/battery_estimate.py` turns a voltage into an estimated percentage.
- `package.sh` / `build.sh` / `.github/workflows/release.yml` build the release archive. The release tag must match the `version` in manifest.json (for example `0.0.1`).

## Development

Copy (or clone) this folder to `/home/pi/.webthings/addons/victron` on the controller. The folder name must be `victron`, the same as the id in manifest.json. Add an empty `.git` folder to skip the checksum check, then install the Python libraries into the `lib` folder:

```
cd /home/pi/.webthings/addons/victron
pip3 install -r requirements.txt -t lib
```

Restart the controller (`sudo systemctl restart webthings-gateway.service`) and enable the addon. Logs: `tail -f -n100 ~/.webthings/log/run-app.log`

The protocol details are based on the open source [victron-ble](https://github.com/keshavdv/victron-ble) project.
