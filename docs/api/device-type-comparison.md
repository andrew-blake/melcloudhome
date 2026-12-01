# Device Type Comparison: Air-to-Air vs Air-to-Water

Quick reference guide comparing Air-to-Air (A/C) and Air-to-Water (Heat Pump) devices in the MELCloud Home API.

> **Implementation Note:** This document provides a complete API comparison. Control endpoints for both device types are implemented in the integration. Telemetry endpoints (section 6) are mostly reference-only - see [melcloudhome-telemetry-endpoints.md](melcloudhome-telemetry-endpoints.md) for implementation status.

**Last Updated:** 2026-07-20

---

## Quick Navigation

- [Endpoint Comparison](#endpoint-comparison)
- [Control Parameters](#control-parameters)
- [Device Architecture](#device-architecture)
- [Operation Mode Semantics](#operation-mode-semantics)
- [Capabilities Structure](#capabilities-structure)
- [Telemetry Measures](#telemetry-measures)
- [Code Examples](#code-examples)

---

## Endpoint Comparison

| Feature                 | Air-to-Air (A/C)                                                                                                     | Air-to-Water (Heat Pump)                                                                                   | Shared?                                                                                                                                                                      |
| ----------------------- | -------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Control**             | `PUT /monitor/ataunit/{id}`                                                                                          | `PUT /monitor/atwunit/{id}`                                                                                | ❌ Different prefix                                                                                                                                                          |
| **User Context**        | `GET /context`                                                                                                       | `GET /context`                                                                                             | ✅ **Same endpoint**                                                                                                                                                         |
| **Context Structure**   | `buildings[].airToAirUnits[]`                                                                                        | `buildings[].airToWaterUnits[]`                                                                            | ⚠️ Parallel arrays                                                                                                                                                           |
| **Schedule Create**     | `POST /monitor/cloudschedule/{id}`                                                                                   | `POST /monitor/atwcloudschedule/{id}`                                                                      | ❌ Different prefix                                                                                                                                                          |
| **Schedule Delete**     | `DELETE /monitor/cloudschedule/{id}/{scheduleId}`                                                                    | `DELETE /monitor/atwcloudschedule/{id}/{scheduleId}`                                                       | ❌ Different prefix                                                                                                                                                          |
| **Schedule Enable**     | `PUT /monitor/cloudschedule/{id}/enabled`                                                                            | `PUT /monitor/atwcloudschedule/{id}/enabled`                                                               | ❌ Different prefix                                                                                                                                                          |
| **Telemetry**           | `GET /telemetry/telemetry/actual`<br/>(unitId as query param, **not called** — ATA live state comes from `/context`) | `GET /report/v1/internaltemperatures`<br/>(unitId as query param, all water temps in one response)         | ⚠️ **Different endpoint** — ATW moved off per-measure telemetry in [ADR-023](../decisions/023-atw-water-temperatures-from-report.md)                                         |
| **Energy**              | `GET /telemetry/telemetry/energy/{id}` (`cumulative_energy_consumed_since_last_upload`)                              | `GET /report/v1/combined-energy` (one local day, ADR-027)                                                  | ⚠️ **Different endpoint**                                                                                                                                                    |
| **Error Log**           | `GET /monitor/ataunit/{id}/errorlog`                                                                                 | `GET /monitor/atwunit/{id}/errorlog`                                                                       | ⚠️ Same pattern, different prefix                                                                                                                                            |
| **Holiday Mode**        | `POST /api/holidaymode`                                                                                              | `POST /api/holidaymode`                                                                                    | ✅ **Same endpoint** — confirmed for ATA 2026-07-20, corrects earlier "ATW exclusive" claim; see [ata-api-reference.md](ata-api-reference.md#protection-modes--holiday-mode) |
| **Frost Protection**    | `POST /api/protection/frost`                                                                                         | `POST /api/protection/frost`                                                                               | ✅ **Same endpoint** — confirmed for ATA 2026-07-20, corrects earlier "ATW exclusive" claim; see [ata-api-reference.md](ata-api-reference.md#protection-modes--holiday-mode) |
| **Overheat Protection** | `POST /api/protection/overheat`                                                                                      | _(unconfirmed — likely same endpoint by symmetry with Frost Protection, not yet tested on an ATW account)_ | ⚠️ Confirmed for ATA only; see [ata-api-reference.md](ata-api-reference.md#protection-modes--holiday-mode)                                                                   |

### Key Observations

- **Shared authentication:** 100% identical (AWS Cognito OAuth)
- **Shared UserContext:** Single endpoint returns both device types
- **Parallel structure:** Endpoints follow same pattern with different prefixes
- **Multi-unit, cross-type batch operations:** Holiday Mode, Frost Protection, and Overheat Protection are single building-level calls, not per-unit — the body takes a `units: {"ATA": [...], "ATW": [...]}` map, so one call can target a mix of both device types at once (confirmed for the `"ATA"` key 2026-07-20; the `"ATW"` key is documented from earlier ATW-only observation, mixing both in one call hasn't been tested).

---

## Control Parameters

### Side-by-Side Comparison

| Category           | Air-to-Air                                            | Air-to-Water                                                           | Notes                  |
| ------------------ | ----------------------------------------------------- | ---------------------------------------------------------------------- | ---------------------- |
| **Power**          | `power` (boolean)                                     | `power` (boolean)                                                      | ✅ Identical           |
| **Temperature**    | `setTemperature`<br/>(single target)                  | `setTemperatureZone1`<br/>`setTankWaterTemperature`<br/>(dual targets) | ❗ ATW has 2 temps     |
| **Temp Range**     | 10-31°C<br/>(mode-specific)                           | Zone 1: 10-30°C<br/>DHW: 40-60°C                                       | ❗ Different semantics |
| **Operation Mode** | `operationMode`<br/>(5 modes)                         | `operationModeZone1`<br/>(3 modes)                                     | ❗ Different modes     |
| **Mode Values**    | Heat, Cool, Automatic,<br/>Dry, Fan                   | HeatRoomTemperature,<br/>HeatFlowTemperature,<br/>HeatCurve            | ❗ Different names     |
| **Fan Control**    | `setFanSpeed`<br/>(Auto, One-Five)                    | N/A                                                                    | ❌ ATA exclusive       |
| **Vane Control**   | `vaneVerticalDirection`<br/>`vaneHorizontalDirection` | N/A                                                                    | ❌ ATA exclusive       |
| **Zone Control**   | Single zone (implicit)                                | `Zone1`, `Zone2` (optional)                                            | ❗ ATW multi-zone      |
| **DHW Control**    | N/A                                                   | `forcedHotWaterMode`                                                   | ❌ ATW exclusive       |
| **Standby**        | `inStandbyMode`                                       | `InStandbyMode`                                                        | ✅ Similar (status)    |
| **Null Pattern**   | Unset fields = null                                   | Unset fields = null                                                    | ✅ Identical           |

### ATA Request Example

```json
{
  "power": null,
  "operationMode": "Heat",
  "setTemperature": 22.0,
  "setFanSpeed": "Auto",
  "vaneVerticalDirection": "Swing",
  "vaneHorizontalDirection": "Auto",
  "inStandbyMode": null,
  "temperatureIncrementOverride": null
}
```

### ATW Request Example

```json
{
  "power": null,
  "setTemperatureZone1": 21,
  "setTemperatureZone2": null,
  "operationModeZone1": "HeatRoomTemperature",
  "operationModeZone2": null,
  "setTankWaterTemperature": 50,
  "forcedHotWaterMode": false,
  "setHeatFlowTemperatureZone1": null,
  "setCoolFlowTemperatureZone1": null,
  "setHeatFlowTemperatureZone2": null,
  "setCoolFlowTemperatureZone2": null
}
```

---

## Device Architecture

### Air-to-Air (A/C)

**Function:** Single-purpose climate control

- Cool or heat a space
- One temperature target
- One operation mode at a time
- Direct control of all functions

**Typical Use:**

- Room air conditioning
- Single-zone heating/cooling
- Immediate response

**Control Flow:**

```
User → Set Mode/Temp → A/C responds immediately
```

### Air-to-Water (Heat Pump)

**Function:** Dual-purpose with 3-way valve (see [architecture](../architecture.md#atw-3-way-valve-behavior))

- Zone 1 heating (underfloor/radiators)
- DHW tank heating

**Typical Use:**

- Whole-home heating
- Domestic hot water
- Slower response (thermal mass)

**Control Flow:**

```
User → Set Targets → System prioritizes → 3-way valve → One task at a time
```

See [architecture documentation](../architecture.md#atw-3-way-valve-behavior) for detailed 3-way valve behavior and state diagram.

---

## Operation Mode Semantics

### Air-to-Air Modes

**5 operation modes (strings):**

- `"Heat"` - Heat the room
- `"Cool"` - Cool the room
- `"Automatic"` - Auto heat/cool (⚠️ NOT "Auto"!)
- `"Dry"` - Dehumidify
- `"Fan"` - Fan only

**Mode determines:**

- What the A/C does
- Temperature range constraints
- Available fan speeds

**Direct control:** User sets mode, A/C does it immediately.

### Air-to-Water Modes

**3 operation modes for Zone 1 (strings):**

- `"HeatRoomTemperature"` - Thermostat mode (maintain room temp)
- `"HeatFlowTemperature"` - Flow temp mode (direct water temp control)
- `"HeatCurve"` - Weather compensation (outdoor temp-based)

**Two types of "mode":**

1. **Control mode** (`operationModeZone1`): HOW to heat
   - User sets this
   - Determines heating strategy

2. **Status mode** (`OperationMode`): WHAT is heating NOW
   - `"Stop"` - Zone 1 idle (target reached)
   - `"HotWater"` - Currently heating DHW
   - _(zone mode)_ - Currently heating Zone 1

**Critical distinction:**

- ATA: `operationMode` is both control AND status
- ATW: `operationModeZone1` = control, `OperationMode` = status

---

## Capabilities Structure

### Comparison Table

| Capability             | Air-to-Air                                                                          | Air-to-Water                                                                                                                            | Notes               |
| ---------------------- | ----------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------- | ------------------- |
| **Temperature Ranges** | Mode-specific<br/>(heat/cool/auto/dry)                                              | Function-specific<br/>(zone/DHW)                                                                                                        | Different semantics |
| **Operation Modes**    | Boolean flags<br/>(hasCool, hasHeat, hasAuto, hasDry, hasFan)                       | Implicit<br/>(always heat-only)                                                                                                         | ATW simpler         |
| **Fan Capabilities**   | `numberOfFanSpeeds`<br/>`hasAutomaticFanSpeed`<br/>`hasSwing`<br/>`hasAirDirection` | N/A                                                                                                                                     | ATA exclusive       |
| **Vane Capabilities**  | `supportsWideVane`                                                                  | N/A                                                                                                                                     | ATA exclusive       |
| **Zone Support**       | N/A                                                                                 | `hasZone2`                                                                                                                              | ATW exclusive       |
| **DHW Support**        | N/A                                                                                 | `hasHotWater`<br/>`minSetTankTemperature`<br/>`maxSetTankTemperature`                                                                   | ATW exclusive       |
| **FTC Model**          | N/A                                                                                 | `ftcModel` (integer)                                                                                                                    | ATW exclusive       |
| **Energy Metering**    | `hasEnergyConsumedMeter`                                                            | `hasMeasuredEnergyConsumption`<br/>`hasMeasuredEnergyProduction`<br/>`hasEstimatedEnergyConsumption`<br/>`hasEstimatedEnergyProduction` | ATW more granular   |
| **Standby**            | `hasStandby`                                                                        | N/A (always present)                                                                                                                    | ATA capability flag |
| **Demand Control**     | `hasDemandSideControl`                                                              | `hasDemandSideControl`                                                                                                                  | ✅ Both             |

### Temperature Range Details

**Air-to-Air:**

```
Heat mode:     10-31°C
Cool/Dry mode: 16-31°C
Auto mode:     16-31°C
Increments:    0.5°C (if hasHalfDegreeIncrements)
```

**Air-to-Water:**

```
Zone 1:        10-30°C (underfloor heating)
Zone 2:        10-30°C (if hasZone2)
DHW:           40-60°C
Increments:    0.5°C or 1°C (if hasHalfDegrees)

⚠️ API-reported ranges may be incorrect - use safe defaults
```

---

## Telemetry Measures

**Note:** Both device types expose `rssi` as a telemetry measure, and the integration reads the Wi-Fi signal from it (ADR-028). The top-level `rssi` field on `/context` stopped updating in September 2026.

### Air-to-Air Measures

**3 primary measures:**

- `roomTemperature` - Current room temp
- `setTemperature` - Target temp
- `rssi` - WiFi signal strength

**Energy (if available):**

- `energyConsumed` - Cumulative kWh

### Air-to-Water Measures

**9 telemetry types:**

**Temperature:**

- `roomTemperatureZone1` - Room temp
- `setTemperatureZone1` - Zone target
- `tankWaterTemperature` - Current DHW temp
- `setTankWaterTemperature` - DHW target

**Flow (hydraulic):**

- `flow_temperature` - System output
- `flow_temperature_zone1` - Zone-specific
- `flow_temperature_boiler` - Boiler output

**Return (hydraulic):**

- `return_temperature` - System return
- `return_temperature_zone1` - Zone-specific
- `return_temperature_boiler` - Boiler return

**Connection:**

- `rssi` - WiFi signal

**Energy (if available):** from `/report/v1/combined-energy`, not this endpoint:

- `interval_energy_consumed` - Energy used (hourly)
- `interval_energy_produced` - Energy generated (hourly)

### Query Pattern Difference

Neither device type polls per-measure telemetry any more. Both read their time series from
`/report/v1/` endpoints, which take the same four parameters. The bounds differ:
`internaltemperatures` and `comfort-graph` take a UTC window whose bounds end in `Z`, while
ATA `trendsummary` names one unit-local day with bounds that carry no `Z` or offset
([ADR-031](../decisions/031-trendsummary-one-local-day.md)).

**Air-to-Air** — outdoor temperature only; live state comes from `/context`:

```
GET /report/v1/trendsummary?unitId={id}&period=Hourly&from=...&to=...
```

**Air-to-Water** — every water temperature in one response, keyed by dataset id:

```
GET /report/v1/internaltemperatures?unitId={id}&period=Hourly&from=...&to=...
```

The per-measure endpoint below is what ATW used before
[ADR-023](../decisions/023-atw-water-temperatures-from-report.md), kept here because the vendor
still serves it:

```
GET /telemetry/telemetry/actual/{id}?from=...&to=...&measure=tank_water_temperature
```

(unitId in path, one measure per request)

---

## Key Differences Summary

### Shared (100%)

- ✅ Authentication (AWS Cognito OAuth)
- ✅ Session management
- ✅ UserContext endpoint
- ✅ Sparse update pattern (nulls ignored)
- ✅ Empty 200 response for control
- ✅ Settings as name-value array
- ✅ Schedule structure (string/int enum split)

### Similar (~90%)

- ⚠️ Endpoint patterns (same structure, different prefix)
- ⚠️ Control flow (PUT with JSON, nulls for unchanged)
- ⚠️ Capabilities object (different fields, same concept)
- ⚠️ Telemetry structure (different measures, same format)

### Different

- ❌ Device architecture (single vs dual-function)
- ❌ Temperature semantics (one target vs two targets)
- ❌ Operation modes (5 vs 3, different meanings)
- ❌ ATA has fan/vane control, ATW doesn't
- ❌ ATW has DHW control, ATA doesn't
- ❌ ATW has multi-unit operations, ATA doesn't
- ❌ ATW has 3-way valve limitation, ATA doesn't

---

## Related Documentation

- **ATA API Reference:** [ata-api-reference.md](ata-api-reference.md)
- **ATW API Reference:** [atw-api-reference.md](atw-api-reference.md)
- **Architecture Decision:** [../decisions/011-multi-device-type-architecture.md](../decisions/011-multi-device-type-architecture.md)
