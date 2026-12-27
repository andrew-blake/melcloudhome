# MELCloud Home

[![hacs_badge](https://img.shields.io/badge/HACS-Default-orange.svg)](https://github.com/hacs/integration)
[![GitHub Release](https://img.shields.io/github/release/andrew-blake/melcloudhome.svg)](https://github.com/andrew-blake/melcloudhome/releases)
[![Installs](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fanalytics.home-assistant.io%2Fcustom_integrations.json&query=%24.melcloudhome.total&label=installs&color=41BDF5)](https://analytics.home-assistant.io/custom_integrations.json)
![License](https://img.shields.io/github/license/andrew-blake/melcloudhome.svg)
[![Test](https://github.com/andrew-blake/melcloudhome/workflows/Test/badge.svg)](https://github.com/andrew-blake/melcloudhome/actions/workflows/test.yml)
[![codecov](https://codecov.io/gh/andrew-blake/melcloudhome/graph/badge.svg?token=WW97CHORNS)](https://codecov.io/gh/andrew-blake/melcloudhome)
[![Code style: ruff](https://img.shields.io/badge/code%20style-ruff-000000.svg)](https://github.com/astral-sh/ruff)
![Python Version from PEP 621 TOML](https://img.shields.io/python/required-version-toml?tomlFilePath=https%3A%2F%2Fraw.githubusercontent.com%2Fandrew-blake%2Fmelcloudhome%2Fmain%2Fpyproject.toml)

Home Assistant custom integration for **MELCloud Home**.

## What's New in v2.7.0

**Entity names set before Home Assistant 2026.11 are kept if this version is installed before Home Assistant first starts on 2026.11.** Home Assistant 2026.11 puts the device name in front of entity names, and saves the earlier name of any renamed entity. Earlier versions of this integration made Home Assistant forget those saved names when it first starts on 2026.11 ([#403](https://github.com/andrew-blake/melcloudhome/issues/403)). Names that were already forgotten can't be brought back.

**New devices are named after the unit in the MELCloud Home account.** Home Assistant builds their entity IDs from the chosen area, the device name and the entity name. Existing entity IDs don't change, so automations keep working.

**Some default labels change.** An air conditioner's climate entity now shows the device's name. The A/C fan and the heat pump's system power switch, tank and zones are named in the Home Assistant language.

**Outdoor temperature on air-to-air units updates again.** On 30 November 2026 MELCloud changed the report this temperature is read from. The sensor stopped updating, then showed `unknown` once Home Assistant restarted ([#423](https://github.com/andrew-blake/melcloudhome/issues/423)). An idle unit's reading can be from the previous day. The `last_reading` attribute shows when it was taken.

See [CHANGELOG.md](CHANGELOG.md) for full history.

## Features

### Air-to-Air (ATA) - Air Conditioning

- Full climate control (power, temperature, modes, fan speeds, vane directions)
- Energy monitoring with Home Assistant Energy Dashboard support
- Sensors (room temperature, outdoor temperature*, WiFi signal, connection status)
- [Real-time updates](#real-time-updates) via WebSocket push, plus 60-second polling (30-minute for outdoor temperature)

*Always created; reads `unknown` on units that don't report an outdoor temperature

### Air-to-Water (ATW) - Heat Pumps

- Zone 1 & Zone 2 climate control with preset modes (Room/Flow/Curve) - Zone 2 auto-detected
- DHW tank control via water heater platform
- System power switch
- Multiple sensors (temperatures, operation status, 6 telemetry sensors)
- Energy monitoring* (consumed, produced, COP - Energy Dashboard compatible)
- Cooling mode* (Cool Room/Cool Flow presets)
- [Real-time updates](#real-time-updates) via WebSocket push

*Auto-detected from device capabilities - see [docs/entities.md](docs/entities.md) for details

## Requirements

- Home Assistant 2025.8.0 or newer
- MELCloud Home account with configured devices
- Internet connection for cloud API access

## Supported Devices

### Air-to-Air (ATA) - Air Conditioning Units

This integration supports Mitsubishi Electric air conditioning units connected via **MELCloud Home** WiFi adapters (MAC-5xx series).

**Supported systems:** Wall-mounted splits, ducted systems, and console units tested and working.

> **Note:** If your system uses the classic **MELCloud** app (not MELCloud Home), use the official Home Assistant MELCloud integration instead.

For complete hardware compatibility including specific models, WiFi adapters, and technical notes, see [SUPPORTED_DEVICES.md](SUPPORTED_DEVICES.md).

### Air-to-Water (ATW) - Heat Pumps

- **Status:** Production-ready (tested on real hardware)
- **Supported systems:** Mitsubishi Electric Ecodan heat pumps with FTC controllers
- **Core features:** Zone 1 & Zone 2 heating, DHW control, 3-way valve systems, telemetry sensors, energy monitoring*
- **Optional features:** Cooling mode (capability-based), energy monitoring (capability-based)

*Feature availability auto-detected from device capabilities

For tested controller models and capability details, see [SUPPORTED_DEVICES.md](SUPPORTED_DEVICES.md).

## Installation

### Marketplace or HACS (Recommended)

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=andrew-blake&repository=melcloudhome&category=integration)

Or manually:

- **Home Assistant 2026.11 and later:** open Settings → Marketplace → **Browse**, search for "MELCloud Home", click **Install**, then **Set up**.
- **Home Assistant 2026.10 and earlier:** open HACS, search for "MELCloud Home", click **Download**, and restart Home Assistant.

### Manual Installation

1. Download the latest release from [GitHub](https://github.com/andrew-blake/melcloudhome/releases)
2. Extract the `melcloudhome` folder to your `custom_components` directory
3. Restart Home Assistant

## Configuration

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=melcloudhome)

Or manually: **Settings** → **Devices & Services** → **Add Integration** → search "MELCloud Home"

Enter your MELCloud Home credentials (email and password). Your devices will be automatically discovered and added.

## Real-Time Updates

Changes made with the remote control, the MELCloud Home app, or a schedule appear in Home Assistant within seconds — no more waiting for the next poll.

It's on by default and there's nothing to set up. If the connection ever drops, the integration automatically falls back to regular 60-second polling, so your devices keep working either way.

**To turn it off:** Settings → Devices & Services → MELCloud Home → **Configure** → switch off "Real-time updates".

The "Real-time updates" sensor (under the MELCloud Home service device, Diagnostic section) shows whether the live connection is currently active.

## Important Notes

### Device Names and Entity IDs

New devices are named after the unit in your MELCloud Home account, for example "Living Room AC". Devices added by earlier versions keep their name, your label and their area.

The name is set once, when the device is created: renaming a unit in the MELCloud Home app doesn't rename its device in Home Assistant.

Home Assistant builds each new entity ID from the area, the device name and the entity name, following your entity ID setting. A fresh install with no areas gets IDs such as `climate.living_room_ac` and `water_heater.heat_pump_tank`. If two units in different buildings share a name, the second gets a `_2` suffix; rename one of them to tell them apart.

If you use areas, rename each device to what it is (for example "Air conditioner") when you pick its area in the setup dialog; [docs/entities.md](docs/entities.md#a-unit-named-after-its-room) explains why and lists the fixes for later.

Existing entity IDs never change, so automations keep working. To find a unit's entities, open its device page.

Each device's serial number is its short ID, such as `melcloudhome_0efc_76db`. It identifies the unit and matches the entity IDs of installs set up by earlier versions.

**Recreate entity IDs:** the ↻ option proposes Home Assistant's own ID, built from the current device name and label. A recreated ID can differ from the old one, so update any automation that uses it.

See [docs/entities.md](docs/entities.md) for the full entity reference.

## Entities

The integration creates the following entities for each device:

**Air-to-Air (ATA) Systems:**

- Climate control (HVAC modes, temperature, fan speeds, swing)
- Fan (fan speed, vane oscillation, unit power; gives HomeKit a speed slider and swing switch)
- Sensors (room temperature, outdoor temperature, WiFi signal, energy consumption)
- Binary sensors (error state, connection status)

**Air-to-Water (ATW) Heat Pumps:**

- Climate control (Zone 1 & Zone 2 heating/cooling with preset modes)
- Water heater (DHW tank control)
- System power switch
- Sensors (temperatures, operation status, telemetry, WiFi signal, energy*)
- Binary sensors (error state, connection status, forced DHW active)

*Energy monitoring auto-detected from device capabilities

**Complete entity reference:** See [docs/entities.md](docs/entities.md) for entity names, control options, and configuration examples.

**Apple HomeKit:** See [docs/homekit.md](docs/homekit.md) for what the fan entity looks like in the Home app, how to get it bridged, and the behaviour that surprises people.

## Troubleshooting

### Integration Not Loading

- Check Home Assistant logs for errors
- Verify your MELCloud Home credentials
- Ensure devices are configured in the MELCloud Home app

### Entities Not Updating

- Check your internet connection
- Verify MELCloud Home service is accessible
- Review the integration logs for API errors

### Out-of-Band Changes Slow to Appear

If changes made with the remote or MELCloud app take up to a minute to show in Home Assistant, real-time updates may not be connected:

- Check the logs for `WebSocket connected` / `WebSocket connection lost` messages
- Verify the toggle is on: Settings → Devices & Services → MELCloud Home → Configure
- Updates still arrive via 60-second polling even when the WebSocket is down

### Removing Old Devices

First remove the obsolete unit from your MELCloud Home account, or have the
owner end a share. Wait for the unit to disappear from the integration's
next poll. In Home Assistant, open the old device under **Settings** →
**Devices & Services** → **MELCloud Home**, then choose **Delete** from its
menu. This removes its local registry entries; it does not delete anything
from MELCloud Home or remove other devices. Check automations that referred
to the old device first.

Removal is refused if the unit still appears in the account, is attached to
another config entry, or a fresh account inventory cannot be confirmed. The
MELCloud Home account service device cannot be removed individually.

### Energy Sensor Shows Unknown

- Some units never report energy: on a multi-split, MELCloud can book the outdoor unit's energy to one indoor unit
- Check whether the unit shows energy in the MELCloud Home app
- After a restart the sensor reads unknown until the first energy fetch finishes

### Export Diagnostics

1. Go to **Settings** → **Devices & Services**
2. Find "MELCloud Home" integration
3. Click the three dots and select "Download diagnostics"
4. Share the file when reporting issues

## API Rate Limiting

The integration uses conservative polling intervals to respect API limits:

- **Climate/Sensors**: 60 seconds
- **Energy Data**: 30 minutes
- **Outdoor Temperature**: 30 minutes

These intervals balance update frequency with API rate limits. Real-time updates don't add polling load — the WebSocket is a single long-lived connection, and it only triggers an extra state refresh when a device actually changes.

## Development & Code Quality

[![Coverage Sunburst](https://codecov.io/gh/andrew-blake/melcloudhome/graphs/sunburst.svg?token=WW97CHORNS)](https://codecov.io/gh/andrew-blake/melcloudhome)

**Test Coverage:**

- Integration tests: Climate control, sensors, config flow, diagnostics
- API tests: Authentication, device control, data parsing
- Quality gates: All PRs require passing tests and coverage checks

**Documentation:**

- [Using MELCloud Home with Apple HomeKit](docs/homekit.md) - What appears in the Home app and how it behaves
- [Architecture Overview](docs/architecture.md) - Visual system architecture with mermaid diagrams
- [Testing Best Practices](docs/testing-best-practices.md) - Development setup and testing guidelines
- [Architecture Decision Records](docs/README.md#architecture-decision-records-adrs) - Key architectural decisions

## Support

- **Issues**: [GitHub Issues](https://github.com/andrew-blake/melcloudhome/issues)
- **Documentation**: [GitHub Repository](https://github.com/andrew-blake/melcloudhome)

## License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

## Disclaimer

This is an unofficial integration and is not affiliated with, endorsed by, or connected to Mitsubishi Electric or MELCloud. Use at your own risk.

## Credits

Developed by Andrew Blake ([@andrew-blake](https://github.com/andrew-blake))

**Contributors:**

- [@mrdjtoto](https://github.com/mrdjtoto) - real-time updates: WebSocket protocol investigation, captures, and implementation (#174-#176)
