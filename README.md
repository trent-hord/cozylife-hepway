# CozyLife Battery Home Assistant Integration

This is a custom integration for Home Assistant to control and monitor CozyLife / Hepway portable batteries.

## Features

- **AC Power Switch**: Turn the AC output on and off.
- **AC Charging Power**: Choose 800W, 1200W, 1500W or 1800W.
- **AC Slow Charging Power**: Choose 100W to 600W, on batteries that report this setting.
- **Battery Level Sensor**: Monitor the battery charge percentage.
- **Output Watts Sensor**: Monitor the current power output.
- **Incoming Watts Sensor**: Monitor incoming power (charging).
- **Minutes Remaining Sensor**: Estimate the remaining battery life.

## Installation

### Option 1: HACS (Recommended)

1. Ensure [HACS](https://hacs.xyz/) is installed in your Home Assistant instance.
2. Go to **HACS** > **Integrations**.
3. Click the **three dots** in the top right corner and select **Custom repositories**.
4. In the **Repository** field, enter the URL of this repository.
5. In the **Category** dropdown, select **Integration**.
6. Click **Add**.
7. Close the modal, find "CozyLife Battery" in the list, and install it.
8. Restart Home Assistant.

### Option 2: Manual Installation

1. Copy the `custom_components/cozylife_battery` directory to your Home Assistant `custom_components` directory.
2. Restart Home Assistant.

## Configuration

1. Go to **Settings** > **Devices & Services**.
2. Click **Add Integration**.
3. Search for **CozyLife Battery**.
4. Enter the **IP Address** (Host) of your battery device.
5. Click **Submit**.

## Usage

Once configured, the following entities will be available:

- `switch.cozylife_battery_ac_power`: Controls the AC power outlet.
- `select.cozylife_battery_ac_charging_power`: Sets the AC charging power.
- `select.cozylife_battery_ac_slow_charging_power`: Sets the AC slow charging power, if the battery reports it.
- `sensor.cozylife_battery_battery_level`: Shows the battery charge percentage.
- `sensor.cozylife_battery_output_watts`: Shows the current output in Watts.
- `sensor.cozylife_battery_incoming_watts`: Shows the incoming power in Watts (charging).
- `sensor.cozylife_battery_minutes_remaining`: Shows the estimated runtime in minutes.

A control changes in Home Assistant only after the battery reports the new value. If the battery refuses, doesn't answer or doesn't confirm the change, Home Assistant shows an error. The change may still have reached the battery, so check the value it reports next. After every change, all readings are fetched again. If that fails, they become unavailable until the next update works.

### Charging power

| Setting | Attribute | Choices | What the manual says |
| --- | --- | --- | --- |
| AC Charging Power | 47 | 800W, 1200W, 1500W, 1800W | Fast charging up to 1800W |
| AC Slow Charging Power | 48 | 100W to 600W, in steps of 100W | Slow charging up to 600W |

**What is confirmed.** The user manual of the Hepway Alpha 2000 gives the two upper limits, in its AC charging section.

**What is not confirmed.** The manual doesn't list the steps below those limits or the attribute numbers, and it covers only the Alpha 2000. No other model has been checked. The integration can't tell which model you have.

Before you use either control, check that the CozyLife app offers the same choices for your battery, and that your outlet and circuit can supply them. If the app shows different choices, don't use the control.

Each control is available only while the battery reports one of its listed values. AC Slow Charging Power is added only if the battery reports one when the integration starts. To check for it again, for example after a firmware update, reload the integration.

## Troubleshooting

If the device does not connect, ensure that:
- The IP address is correct and static (recommended).
- The device is on the same network as Home Assistant.

If AC Slow Charging Power is missing, your battery didn't report it. See [Charging power](#charging-power).

## Tests

The tests use a pretend battery on your own computer and don't need Home Assistant or a real battery:

```
python3 -m unittest discover tests
```
