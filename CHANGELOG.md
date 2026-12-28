# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [2.8.0] - 2026-12-29

### Added

- An old device can be removed from its page in Home Assistant once its unit is no longer in the MELCloud Home account. Previously the only way was to delete the whole integration. A unit that is still in the account can't be removed. The steps are in the README under "Removing Old Devices". (thanks @sevii-ia, #444)
- Polish translation (thanks @szymek-byte), and Ukrainian and Russian translations (thanks @sevii-ia)

### Fixed

- The setup and re-authentication screens showed "Invalid email or password" when login failed because of a network error, a timeout or an unexpected reply from MELCloud. They now show a connection error, and the Home Assistant log says where login stopped. (#459)
- When MELCloud refused a request straight after a successful login, Home Assistant asked for the password and stopped updating until it was entered. The integration now keeps polling and recovers by itself. (#459)
- When MELCloud couldn't be reached or returned an error at startup, Home Assistant showed "Failed to fetch initial data. Please try again later." It now shows the cause, such as a timeout. On Home Assistant 2026.11 and later, it waits at least two minutes before retrying after a MELCloud server error. (#449)
- The `melcloudhome.force_refresh` action failed when it found a new unit in the MELCloud Home account. It now completes. (#442)

## [2.7.0] - 2026-12-03

### Fixed

- **Entity names set before Home Assistant 2026.11 are kept if this version is installed before Home Assistant first starts on 2026.11.** Earlier versions of this integration made Home Assistant forget the names on that first start. Names that were already forgotten can't be brought back. Removing the integration and adding it again also makes Home Assistant forget the names. (#403)
- **Outdoor temperature on air-to-air units updates again.** On 30 November 2026 MELCloud changed the report the integration reads this temperature from. After the change the sensor stopped updating. It showed `unknown` once Home Assistant restarted. The log showed a "MELCloud service unavailable during outdoor temperature, backing off" warning for each unit on every poll. Because a unit reports outdoor temperature only while it runs, an idle unit's reading can be from the previous day. The sensor's `last_reading` attribute shows when the reading was taken. (#423)

### Changed

- **Existing entity IDs don't change**, so automations keep working. New devices are named after the unit in the MELCloud Home account and get no area. Home Assistant builds their entity IDs.
- **Some default entity names change.** An air conditioner's climate entity that was never renamed now shows the device's name: "Living Room AC Climate" becomes "Living Room AC". The A/C fan, and the heat pump's system power switch, tank and zones, are named in the Home Assistant language. In English, "System Power" becomes "System power". On Home Assistant 2026.11, an air conditioner's climate entity with an area of its own shows a repair. To clear it, set the area on the device, or give the entity a name.
- **The Apple Home app keeps the tile names it got when each accessory was paired.** To change a tile's name, rename it in the Home app.
- Renaming a device, entity IDs that repeat the room, and units that share a name are covered in [docs/entities.md](docs/entities.md). An entity added later to an existing install can get an ID that repeats the building name, which can be edited in the entity's settings. Each device page shows a serial number that identifies the unit. Diagnostics downloads no longer contain unit or building names or full IDs.

## [2.6.4] - 2026-11-21

### Fixed

- Home Assistant 2026.11 logged deprecation warnings from the air conditioner, heat pump and hot water tank entities at startup, because Home Assistant ends support for the way these entities reported temperatures in 2027.11. The entities now report temperatures the way Home Assistant 2026.11 expects, so the warnings stop. (thanks @puppycod, #400)
- An air conditioner in Heat showed its action as idle once the room temperature was within 0.5 °C below the setpoint, while the unit was still heating. Cool did the same within 0.5 °C above the setpoint. The action now shows heating or cooling until the room temperature reaches the setpoint, and history and automations count that time as heating or cooling. Auto mode is unchanged. The integration works out the action from the room temperature and the setpoint, so a unit that keeps heating at or above its setpoint, or cooling at or below it, shows idle while it does. (#404)

## [2.6.3] - 2026-11-15

### Fixed

- Heat pump (ATW) flow and return temperatures could stop updating for hours while the heat pump was running. A heat pump sends its readings on a regular cycle, and when that cycle landed exactly on the minute, the integration mistook the readings for filler points that MELCloud adds to its charts and ignored them. Outdoor temperature on heat pumps and air conditioners uses the same check and gets the same fix. (thanks @Pipazoid, #394)

## [2.6.2] - 2026-11-01

### Fixed

- Home Assistant no longer logs four deprecation warnings about the device registry from this integration when it starts. The code behind them stops working in Home Assistant 2027.9, and the integration would then fail to start up. (thanks @budziam, #368, #372)

## [2.6.1] - 2026-10-09

### Changed

- Each newer Wi-Fi signal `last_reading` registers a state change, so a state trigger on the Wi-Fi signal sensor with no **From** or **To** fires more often. To fire only when the signal changes, set the trigger's **To** to **Any state (ignoring attribute changes)**, or use `to: null` in YAML. (#350)

### Fixed

- The Wi-Fi signal sensor shows a live value again on air conditioners and heat pumps. MELCloud stopped updating the value the integration read, so from early September the sensor was stuck at one value, usually -30. The integration now reads the Wi-Fi history the MELCloud Home app shows, every 30 minutes, and the sensor gains a `last_reading` attribute with the time the unit sent the value. Some units send it only when it changes, so `last_reading` can be hours old while everything is working. After a restart the sensor reads "unknown" until its first Wi-Fi update: usually within a minute, occasionally not until the next update 30 minutes later. (#350)
- Air conditioner energy sensors now show their saved total shortly after a restart or reload. An air conditioner that hadn't used energy in the last day showed "unknown" until it next used energy, which could take hours or days. A Group helper summing such a sensor was also affected, and its hourly history on the Energy dashboard was distorted around the gap. Hours already distorted are not corrected. Heat pump energy sensors were not affected. (#343)

## [2.6.0] - 2026-10-02

### Added

- Fan speed and vane swing now work from HomeKit. Each air conditioning unit gets a fan entity with its power, fan speed and vane swing (a unit that reports no fan speeds gets none). The climate entity is unchanged and keeps its fan speed and vane dropdowns, including the individual vane positions. Some HomeKit bridge setups need telling about the new entity; see [docs/homekit.md](docs/homekit.md). (#318)

### Changed

- Applying a scene now sends every setting, even to units already at target, half a second apart, so a large scene can take noticeably longer. A command given meanwhile still arrives.

### Fixed

- Every command is now sent to the unit. Changing a setpoint, fan speed or vane and changing it straight back did nothing the second time, turning a unit off shortly after turning it on lost the off, and choosing a value in Home Assistant that you had just set in the MELCloud app sent nothing. (#310)
- A setting you change now shows its new value straight away instead of waiting for the next update from MELCloud. MELCloud can take up to a minute to catch up, so a value may briefly flick back before settling.
- Setting a mode and a temperature in one step now sets both. The `climate.set_temperature` and `water_heater.set_temperature` services ignored the mode, so "heat to 21" left a unit that was off still off. **If an automation passes a mode it does not want applied, remove it from the call.** A mode the unit does not support is now refused with an error.
- One or two failed requests to MELCloud in a row no longer make every entity "unavailable". Entities keep their last values, a warning is logged each time, and a third failure in a row still shows as unavailable. (#309)
- A change from the MELCloud app or remote control could abort a fetch already in progress, briefly making entities unavailable and logging "Fetching melcloudhome data recovered" with nothing to recover from. The fetch now always completes.
- Heat pump (ATW) energy sensors now rise during the hour. MELCloud often held back the current hour until it had ended, so energy consumed, energy produced and COP could lag by up to about 90 minutes. The integration now reads heat pump energy from the same source as the MELCloud Home app, which fills in during the hour. Air conditioner (ATA) energy is unchanged. (#333)
- More heat pump energy now lands in the hour it was used. Energy used to be fetched every 30 minutes from whenever Home Assistant started, so energy used late in an hour often landed in the next hour's bar on the Energy dashboard. It is now fetched shortly before each hour and half hour. Totals are unchanged.
- The integration could stop updating after MELCloud asked it to sign in again, leaving every device on its last values until it was reloaded or Home Assistant restarted. (#336)

## [2.5.0] - 2026-09-02

### Added

- New "Actual fan speed" sensor for air conditioning units: the speed a unit is really running at, which on units set to "Auto" was not visible before. It follows the fan rather than the compressor, so a low speed does not mean cooling has stopped. A speed the integration does not recognise shows as "unknown" and logs a warning; please report the value if you see it. (thanks @lackas)
- Outdoor temperature now warns when it stops working: one log line naming the unit when a poll fails, and one when it recovers. The sensor keeps its last value meanwhile.
- Heat pump (ATW) flow and return temperature sensors gained a "last reading" timestamp, showing when the unit recorded the value rather than when Home Assistant fetched it. MELCloud's readings for these can be hours old. (#200)

### Changed

- The "last reading" timestamp updates whenever a fresher reading arrives, so flow and return temperature sensors now register a state change even when the temperature is unchanged. Automations triggering on any state change will fire more often; trigger on the value instead. Outdoor temperature sensors have behaved this way since v2.4.0. (#200)
- Heat pump (ATW) flow and return temperatures now show "unknown" when MELCloud stops reporting them, instead of holding the last value. A stale reading looks identical to a live one on a dashboard or a history graph, so a sensor that had quietly stopped updating was indistinguishable from a working one.
- Expect a small one-off step in flow and return temperature history at this version. These readings now come from the same source as the MELCloud Home app's water temperature chart, which reports slightly different values: 55.8 °C where the old one said 56.0 °C on the same unit at the same moment.
- Devices and entities appear as soon as Home Assistant starts rather than waiting for the first readings, which could take a minute on larger installs. Energy and temperature sensors may briefly show "unknown" after a restart. (#263)

### Fixed

- With two MELCloud accounts configured, each account's energy totals kept overwriting the other's, so energy sensors jumped backwards after restarts and corrupted long-term statistics. Each account now keeps its own totals, carried over automatically on the first restart after upgrading. That first restart shows the backwards jump one final time as each account takes over its own copy; statistics already corrupted by earlier jumps are not repaired, and issue #290 describes how to clean them up. Installs with a single account are unaffected. (#290)
- Energy totals stopped increasing. From 28 August MELCloud stopped returning the most recent 24 hours of energy data, so sensors silently stopped counting while still looking healthy. Anything missed while a sensor was stuck is picked up on the first update after upgrading. (#294)
- Energy readings no longer produce "decrease" warnings in the log. Recorded totals were correct throughout, so there is no history to repair.
- Outdoor and water temperatures were older than they appeared. Readings are timestamped in the unit's local time but were read as UTC, so these sensors both missed recent data and reported it as fresher than it was. UK installs in winter were unaffected; everywhere else was out by the local offset.
- Heat pump (ATW) flow and return temperatures update far more reliably. The request they used failed most of the time, so these sensors regularly sat on readings hours old. They now come from the same source as the MELCloud Home app's water temperature chart. A reading can still be older than the last hour when an idle heat pump stops sending them, which is normal.
- Heat pump (ATW) outdoor temperature could get stuck at a wrong value, such as 0, with no way to tell. It now comes from the same source as the app's Comfort graph. (#251)
- Air conditioning (ATA) outdoor temperature could fail to update because its request looked back over a week, which the MELCloud API could reject. It now looks back 48 hours, so a unit idle longer than that shows "unknown" until used again.
- Heat pumps (ATW) no longer get sensors for hardware they don't have. Up to seven per single-zone heat pump were created that could never show a real reading, because MELCloud reports absent hardware as plausible-looking data. The removed sensors show as unavailable and Home Assistant offers to delete them: click the entity, then the cog, then Delete. (#264, #266)
- Dutch and Vietnamese names for the holiday mode date sensors read as instructions rather than labels. (#255)
- Diagnostics downloads could contain a real device or building name inside entity IDs, even though the named fields were redacted. (#262)

## [2.4.1] - 2026-08-14

### Added

- Norwegian (nb) translations (thanks @Jan-Arild-Blekken)

### Fixed

- Sensor and binary sensor names (WiFi signal, Room temperature, Frost protection, Holiday mode, and others) always displayed in English regardless of your Home Assistant language setting. Identified and diagnosed by @Jan-Arild-Blekken. (#240)

### Changed

- New devices (and fresh installs) will get entity IDs that follow your Home Assistant language, not just English, for a few diagnostic sensors — including the COP sensor and the minimum/maximum frost and overheat protection sensors — now that they're generated correctly from the translated name rather than the raw internal key. Existing entities are unaffected.

## [2.4.0] - 2026-08-01

### Added

- **Real-time updates**: changes made with the remote control, the MELCloud Home app, or a schedule now appear in Home Assistant within seconds instead of up to a minute. On by default with nothing to set up; if the connection drops, the integration falls back to regular polling automatically. Contributed by @mrdjtoto. (#176, #185)
- "Real-time updates" sensor showing whether the live connection is active. (#187)
- **Frost protection, overheat protection and holiday mode for air conditioning units**: each unit now shows whether these modes are set up, the temperature limits they use, and the start and end dates of holiday mode. A mode reads "on" when it is set up, not only while it is actively running. For viewing only — you still switch these modes on and off in the MELCloud Home app or on the remote control. Contributed by @mrdjtoto. (#205)
- Outdoor temperature sensors now include a "last reading" timestamp showing when the reading was actually taken. MELCloud's outdoor temperature can be several hours old, especially overnight, so this tells you how current the value really is. Contributed by @mrdjtoto. (#173, #224)
- Error state sensors now include the error code reported by the unit, which is useful when reporting a fault to an installer. Contributed by @mrdjtoto. (#172)

### Changed

- Requires Home Assistant 2025.8.0 or newer. On older versions, HACS will not offer this update — upgrade Home Assistant first. (#185)
- **New entities appear after upgrading.** MELCloud reports a frost protection setting for every air conditioning unit, so each one gains a "Frost protection" sensor with minimum and maximum temperatures — even if you have never used the feature. "Overheat protection" and "Holiday mode" appear only on units where you have set them up (these modes are managed by the account owner in the MELCloud Home app); a mode set up for the first time appears after Home Assistant next restarts. (#205)
- **Sensors show "unknown" instead of "unavailable" when a reading is missing.** "Unavailable" now means only that the device cannot be reached - MELCloud down, the unit offline, or its sharing removed. A sensor whose unit is reachable but has not supplied that particular value - outdoor temperature while a unit is idle, for example - reads "unknown". If an automation of yours checks these sensors for "unavailable", update it; templates using `has_value()` behave exactly as before. (#222)
- Now available directly in the HACS default repository — search "MELCloud Home" in HACS to install, no need to add it as a custom repository. Existing installs via the custom repository keep working as-is; removing the custom repository entry is optional cleanup, not required. (#83)

### Fixed

- WiFi signal sensor on heat pumps showed a stale signal strength instead of the current one. (#204)
- Room temperature and WiFi signal sensors could go missing entirely. If Home Assistant restarted while an air conditioning unit was offline or not reporting, those sensors were never created, and only came back after reloading the integration. They are now always created and simply show as "unknown" until a reading arrives. (#219)
- The "sign in again" prompt was missing its wording. When MELCloud needed you to re-enter your password, the dialog appeared with no title or explanation, and showed placeholder text instead of your language. It now reads properly in all 13 supported languages. (#209)
- Heat pump flow and return temperature sensors could be missing after a restart. They were only created if a reading had already arrived, so a brief connection problem while Home Assistant was starting made them disappear until you reloaded the integration. They are now always created, and show as "unknown" if your heat pump does not report that particular reading - if several of them stay "unknown" permanently, please let us know in a GitHub issue. (#220)
- Outdoor temperature sensors could go missing after a restart. The sensor was only created if its first reading happened to arrive during startup, so a brief connection problem could drop it for the whole session until you reloaded - and on air conditioning units that share one outdoor unit, one could disappear while the other kept working. They are now always created and show as "unknown" until a reading arrives. (#226)

## [2.3.5] - 2026-07-06

### Added

- Diagnostic tool `tools/find_corrupt_energy_readings.py` that scans your Home Assistant statistics for energy spikes caused by corrupt cloud readings and tells you exactly which entity and timestamp to fix. See `tools/README.md` for setup and step-by-step fix instructions. (#161)

### Fixed

- Corrupt hourly energy readings from the MELCloud cloud (~6,553 kWh for a single hour) are now rejected instead of being added to the energy sensor, which could permanently inflate totals and corrupt the Energy Dashboard. A warning is logged once per rejected reading. (#161)
- Installs that already accumulated a corrupt reading have the affected energy sensor reset to 0 automatically on upgrade, and it counts normally from there. Note this does not repair Energy Dashboard history: spikes already recorded there need a one-time manual fix (see `tools/README.md`). (#161)

## [2.3.4] - 2026-06-18

### Added

- Outdoor temperature sensor for ATW heat pump devices (Ecodan, Hydrobox). The sensor reads directly from the regular polling response — no additional API calls needed. (#143)

### Fixed

- Indoor units on multi-zone systems occasionally flash or fault when turned on via HA (#132)

### Security

- Sensitive data (email addresses, IP addresses) could appear in diagnostic reports and log files (#130)

## [2.3.3] - 2026-06-04

### Added

- Vietnamese (vi) translations (thanks @0jar)
- Confirmed support for MSZ-HR25VFK2 and MSZ-HR35VFK indoor units (thanks @FerranMartin and @HansOtten)

### Fixed

- Outdoor temperature sensor stuck `unavailable` for mostly-idle units. The integration now uses the `Daily` report period instead of `Hourly` — the hourly window silently drops data for units inactive for more than ~1 hour. Units idle at startup are also re-probed every 30 minutes so the sensor recovers automatically when the AC next runs, without needing an HA restart. ([#110](https://github.com/andrew-blake/melcloudhome/issues/110))

## [2.3.2] - 2026-04-22

### Added

- Greek (el) translations (thanks @h-ram)

## [2.3.1] - 2026-04-20

### Fixed

- Vertical swing mode "Swing" silently ignored on A/C units without horizontal vanes (e.g. MSZ-HR25VFK2). The integration now sends vane commands per axis — matching the official MELCloud app — instead of always sending both axes together. ([#100](https://github.com/andrew-blake/melcloudhome/issues/100))

## [2.3.0] - 2026-04-16

### Added

- Dutch (nl) translations (thanks @yw13931835525-cyber)
- French (fr) translations (thanks @pfauchet)
- Turkish (tr) translations (thanks @freedomwarriorx86)
- Clear error messages when MELCloud servers are unavailable

### Changed

- Migrated from web BFF to mobile BFF API with OAuth 2.0 PKCE authentication

## [2.2.5] - 2026-04-04

### Added

- Swedish (sv) translations (thanks @MHultman)
- HACS default repository preparation: render_readme, workflow_dispatch validation trigger (thanks @sginestrini)

## [2.2.4] - 2026-04-04

### Added

- Spanish (es) translations (thanks @gabrnavarro)

### Changed

- Updated pre-commit hooks: ruff v0.8.4→v0.15.9, mypy v1.13.0→v1.20.0, pre-commit-hooks v5→v6, codespell v2.3.0→v2.4.2

## [2.2.3] - 2026-04-02

### Added

- German (de) and Thai (th) translations (thanks @thaikolja)
- Finnish (fi) translations (thanks @zrajna)
- Portuguese (pt) translations (thanks @tixastronauta)

## [2.2.2] - 2026-04-02

### Added

- Italian (it) translations (thanks @sginestrini)

## [2.2.1] - 2026-02-19

### Changed

- Updated README "What's New" section to reflect v2.2.0 Zone 2 support

## [2.2.0] - 2026-02-15

### Added

- **Zone 2 support** for Air-to-Water (ATW) devices with automatic capability detection
  - Climate entity with full HVAC control (heating/cooling, preset modes, temperature)
  - Zone 2 room temperature sensor
  - Zone 2 flow and return temperature telemetry sensors
  - Shared base class architecture for consistent Zone 1/Zone 2 behavior

## [2.1.0] - 2026-02-08

### Added

- **Outdoor Temperature Sensor** for Air-to-Air (ATA) devices with automatic capability discovery (30-minute updates)

## [2.0.0] - 2026-01-24

**Air-to-Water (ATW) heat pump support is now production-ready.**

### Added

**Air-to-Water (ATW) Heat Pump Support:**

- Climate platform for Zone 1 with heating/cooling\*, preset modes (Room/Flow/Curve), and temperature control (10-30°C)
- Water heater platform for DHW tank control (40-60°C, Eco/High demand modes)
- Switch platform for system power control
- Sensors: Zone 1 temperature, tank temperature, operation status, WiFi signal (RSSI), 6 telemetry sensors (flow/return temperatures)
- Energy monitoring\*: Sensors for consumed energy (kWh), produced energy (kWh), and COP (efficiency ratio) - compatible with Home Assistant Energy Dashboard
- Binary sensors: Error state, connection state, forced DHW mode indicator
- 3-way valve logic with automatic priority management between space heating and DHW
- Capability-based feature detection for energy monitoring and cooling mode

\*Feature availability auto-detected from device capabilities.

**Development Tools:**

- Local Docker Compose development environment with mock API server (2 ATA + 1 ATW test devices)
- Automated deployment tool for remote testing

### Changed

- **ATA Climate State Attributes Now Lowercase** - State values for `fan_mode`, `swing_mode`, and `swing_horizontal_mode` are now lowercase per Home Assistant standards.
- **Migration required:** Change `state_attr('climate.entity', 'fan_mode') == 'Auto'` → `== 'auto'`
- Entity naming pattern updated to `has_entity_name=True` for Home Assistant compatibility. Device names now show friendly locations (e.g., "Living Room") instead of UUIDs. Entity IDs include descriptive suffixes (e.g., `_climate`, `_zone_1`, `_tank`). Existing installations: Entity IDs preserved, device names automatically updated.

### Fixed

- Request pacing prevents 429 errors when scenes/automations control multiple devices simultaneously (minimum 500ms spacing between API requests)
- Water heater temperature control respects device capability (whole degree vs half degree steps)
- "Recreate entity ID" button now generates stable IDs instead of breaking automations
- Memory leak in config flow - Client sessions now properly closed when login fails

### Acknowledgments

Thanks to [@pwa-2025](https://github.com/pwa-2025) and [@Alexxx1986](https://github.com/Alexxx1986) for providing guest building access, enabling real hardware testing and validation of ATW features.

## [2.0.0-rc.2] - 2026-01-23

**Beta Release: Authentication and Performance Fixes**

### Fixed

- **Reauth flow after power outages** - Integration now automatically recovers when credentials expire instead of getting stuck in broken state (Fixes #39)
  - Added Home Assistant reauth flow support (`async_step_reauth`, `async_step_reauth_confirm`)
  - Handles "already authenticated" edge case when auth cookies outlive API session
  - Prompts user to re-enter password when authentication fails
  - No more manual reconfiguration or HA restart required after power outages

- **Memory leak in config flow** - Client sessions are now properly closed when login fails during setup, reauth, or reconfigure
  - Previously leaked aiohttp ClientSession, TCP connections, memory buffers, and SSL contexts with each failed login attempt
  - Added `try-finally` pattern to ensure `client.close()` always called
  - Affects user setup, reauth, and reconfigure flows

- **Login performance** - Removed unnecessary 3-second delay after OAuth login
  - Chrome DevTools testing confirmed session is ready immediately after OAuth redirect
  - Login now completes as soon as OAuth finishes (3 seconds faster)
  - Affects initial setup, reauth after credential expiration, and reconfiguration

### Changed

- Mock server now validates passwords for authentication testing (accepts any password except 'WRONG_PASSWORD')

## [2.0.0-rc.1] - 2026-01-23

**Major Release: Air-to-Water (ATW) Heat Pump Support**

### Added

**Air-to-Water (ATW) Heat Pump Support:**

- **Climate Platform** (Zone 1): Heating/cooling*control, temperature setting (10-30°C), preset modes (Room/Flow/Curve), HVAC modes (OFF/HEAT/COOL*)
- **Water Heater Platform** (DHW Tank): Temperature control (40-60°C), operation modes (Eco/High demand)
- **Switch Platform** (System Power): Primary power control
- **Sensors**: Zone 1 temperature, tank temperature, operation status, WiFi signal (RSSI), 6 telemetry sensors (flow/return temperatures)
- **Energy Monitoring\***: Energy consumed (kWh), energy produced (kWh), COP (efficiency ratio) - compatible with Home Assistant Energy Dashboard
- **Binary Sensors**: Error state, connection state, forced DHW mode active
- **3-Way Valve Logic**: Automatic priority management between space heating and DHW
- **Capability-Based Features**: Energy monitoring and cooling mode auto-detected from device capabilities

\*Feature availability depends on device capabilities

**Tested Devices:**

- ERSCVM2D: Full features (heating, cooling, energy monitoring, telemetry)
- EHSCVM2D: Core features (heating-only, telemetry, no energy monitoring)

**Development Tools:**

- Local Docker Compose development environment with mock API server (2 ATA + 1 ATW test devices)
- Mock server supports energy, RSSI, and cooling endpoints
- Automated deployment tool for remote testing
- Upgrade verification tooling

### Changed

- Entity naming pattern updated to use `has_entity_name=True` for Home Assistant compatibility
  - Device names show friendly locations (e.g., "Living Room") instead of UUIDs
  - Entity IDs include descriptive suffixes (e.g., `_climate`, `_zone_1`, `_tank`)
  - Existing installations: Entity IDs preserved, device names automatically updated
  - No action required for existing users

- **ATA Climate State Attributes Now Lowercase**
  - State values for `fan_mode`, `swing_mode`, and `swing_horizontal_mode` are now lowercase per HA standards
  - Migration: Change `state_attr('climate.entity', 'fan_mode') == 'Auto'` → `== 'auto'`

### Fixed

- **Rate limiting:** Add request pacing to prevent 429 errors when scenes/automations control multiple devices simultaneously. The integration now enforces a minimum 500ms spacing between API requests, preventing MELCloud from rejecting rapid-fire requests. This is especially important for ATW heat pump devices which have multiple entities (zones + DHW + power) that may be controlled together.
- ATW zones showing IDLE when actively heating - added support for undocumented `"Heating"` operation status
- Water heater temperature control respects device capability (whole degree vs half degree steps)
- "Recreate entity ID" button now generates stable IDs instead of breaking automations
- Zone 1 heating status display - correctly shows HEATING when valve serves zone
- Blank icon button labels in thermostat cards for ATA and ATW

### Acknowledgments

Special thanks to [@pwa-2025](https://github.com/pwa-2025) and [@Alexxx1986](https://github.com/Alexxx1986) for providing guest building access, enabling real hardware testing and validation of ATW features.

## [1.3.4] - 2025-12-09

### Fixed

- **Energy monitoring accuracy** - Fixed critical bug causing 60-75% undercount of energy consumption
  - Root cause: API returns progressive updates for same hour (values increase as data uploads)
  - Fix: Implemented delta-based tracking to handle increasing values correctly
  - Impact: Energy values now match MELCloud app and wall display
  - Migration: Automatic from v1.3.3, no user action required
  - Closes #23

### Changed

- Increased energy API query window from 2 hours to 48 hours
  - Enables recovery from outages up to 48 hours
  - Handles reboots during hour updates without data loss

## [1.3.3] - 2025-12-01

### Security

- Replace URL substring checks with proper URL parsing in authentication flow
- Fix 9 CodeQL security alerts (3 HIGH, 6 MEDIUM severity)

### Added

- CONTRIBUTING.md with contribution guidelines and API discovery methodology
- SUPPORTED_DEVICES.md with hardware compatibility details
- SECURITY.md with security policy
- testing-best-practices.md guide
- Explicit workflow permissions for GitHub Actions

### Changed

- Confirm all four WiFi adapter families: MAC-597, MAC-577, MAC-567, MAC-587
- Add MSZ-LN35VG2B and MSZ-LN25VGWRAC to tested indoor units
- Update GitHub Actions dependencies (checkout v6, setup-python v6, setup-uv v7)

### Removed

- Redundant lint.yml workflow

**Note:** No functional changes. Authentication and HVAC control behaviour identical to v1.3.2.

## [1.3.2] - 2025-11-26

### Changed

- Internal documentation cleanup

## [1.3.1] - 2025-11-26

### Fixed

- LICENSE badge in README (removed clickable link to prevent HACS from creating malformed URLs)

## [1.3.0] - 2025-11-26

### Added

- **Automatic session recovery**: Climate service calls now automatically recover from session expiry with retry and re-authentication
- **Debounced coordinator refresh**: Prevents race conditions when scenes or automations make multiple rapid service calls
- **Smart deduplication**: Skips redundant API calls when values haven't changed, reducing API load by ~70% for typical scene activation
- **Enhanced deployment tool**: Improved reliability with retry logic and better error diagnostics

### Fixed

- **Session expiry errors**: Climate service calls no longer fail with "Session expired" errors
- **Race conditions**: Multiple rapid service calls from scenes now properly debounce refresh to prevent stale state
- **Duplicate API calls**: Eliminated redundant calls (e.g., vanes being set 3x with same values)
- **Energy polling exception handling**: Authentication failures now properly trigger repair UI instead of being silently logged
- **Deployment tool**: Fixed intermittent SSH failures when running under `uv run`

### Changed

- **Authentication failure notification**: Auth failures now immediately show repair UI (instead of retry with backoff) for faster user notification
- **Service call flow**: All climate service calls now use coordinator wrappers for consistency

### Technical Details

- Coordinator-based retry mechanism with asyncio.Lock and double-check pattern
- 5 new coordinator wrapper methods with session recovery
- Debounced refresh with 2-second delay for rapid service calls
- State-aware deduplication to prevent unnecessary API calls
- 12 new integration tests including concurrent call and deduplication tests
- Modern Python 3.11+ type hints with deferred annotation evaluation
- SSH robustness improvements (disable multiplexing, retry logic)

## [1.2.0] - 2025-11-25

### Added

- **Automatic Device Discovery**: New devices added to your MELCloud account are automatically detected and entities created without manual intervention
- Persistent notification when new devices are discovered
- Integration automatically reloads to create entities for new devices

### Changed

- **BREAKING**: Entity ID prefix changed from `melcloud_` to `melcloudhome_` for consistency with integration domain
  - Old: `climate.melcloud_0efc_76db`
  - New: `climate.melcloudhome_0efc_76db`
  - **Action required**: Update any automations, dashboards, or scripts referencing old entity IDs

### Fixed

- ADR-009 incorrectly referenced "MAC addresses" instead of "UUIDs" for entity ID generation

## [1.1.0] - 2025-11-25

### Added

- Reconfigure flow for updating credentials without removing the integration
- `force_refresh` service for manual data refresh

## [1.0.0] - 2025-11-18

### Added

- Initial release
- Full HVAC control (power, temperature, mode, fan speed, swing modes)
- Energy monitoring with persistent storage
- Room temperature sensor
- WiFi signal strength sensor
- Error state binary sensor
- Connection status binary sensor
- Diagnostics support
