# Supported Devices

This document lists hardware tested with the **MELCloud Home** Home Assistant custom integration.

> **Note:** This integration is _unofficial_ and targets **MELCloud Home** only, not the legacy **MELCloud** service.

---

## Compatibility Check

### Is your WiFi adapter supported?

This integration **only works with MELCloud Home** (not the legacy MELCloud app).

**✅ Compatible WiFi adapters:**

- MAC-567
- MAC-577
- MAC-587
- MAC-597

**❌ Not supported:**

- Legacy MELCloud adapters → Use the official [Home Assistant MELCloud integration](https://www.home-assistant.io/integrations/melcloud/) instead

> **How to check:** If your system uses the **MELCloud Home** mobile app, you're compatible. If it uses the classic **MELCloud** app, use the official HA integration.

---

## Air-to-Air (ATA) Systems

Air-to-Air systems are air conditioning units (wall-mounted, ducted, or console) that provide heating and cooling.

### Confirmed Working Models

| Indoor Unit               | WiFi Adapter        | Type              | Notes                 |
| ------------------------- | ------------------- | ----------------- | --------------------- |
| MSZ-AY20VKGP              | MAC-577             | Wall split        |                       |
| MSZ-AY25VKGP              | MAC-577             | Wall split        | Energy tracking works |
| MSZ-AY25VGK / VGK2        | MAC-597             | Wall split        | Single or multi-split |
| MSZ-AY35VKGP              | MAC-577             | Wall split        |                       |
| MSZ-AY42VKGP              | MAC-577             | Wall split        |                       |
| MSZ-AY50VGK               | MAC-587             | Wall split        | Energy tracking works |
| MSZ-HR25VFK2              | MAC-597             | Wall split        |                       |
| MSZ-HR35VFK               | MAC-577             | Wall split        |                       |
| MSZ-LN25VGWRAC            | MAC-587             | Wall split        | Multi-split           |
| MSZ-LN35VG2B              | MAC-597             | Wall split        |                       |
| MFZ-KT50VG                | MAC-587             | Console           |                       |
| PEAD-M50JA2 + SUZ-M50VAR2 | MAC-587 + PAR-41MAA | Ducted commercial | Energy tracking works |
| PEAD-M71JAQ               | MAC-587             | Ducted            |                       |

> **Note:** Model suffixes may vary by region (VG/VGK/VGK2). Similar models likely work but are untested.

### Multi-Split & Topology Notes

**Multi-split systems:** ✅ Confirmed working

- Multiple indoor units report correctly as separate entities
- ⚠️ **Energy tracking limitation**: Some multi-split indoor units may not report individual energy consumption (API/hardware limitation, also affects official MELCloud Home app)
- Do not set units to Auto or conflicting Heat/Cool modes on linked indoor units

**Ducted systems:** ✅ Confirmed working

- Both residential and commercial ducted systems tested

**Console units:** ✅ Confirmed working

**Commercial / VRF systems:** Limited support - Only works if they appear as standard devices in MELCloud Home app

---

## Air-to-Water (ATW) Heat Pumps

Air-to-Water systems are heat pumps for underfloor heating/radiators and domestic hot water (DHW).

### Production Status

ATW support is **production-ready** - Available in v2.0.0 and tested on real hardware.

**Current Implementation (v2.0.0):**

- Zone 1 heating/cooling* control ✓
- DHW tank control ✓
- System power control ✓
- Temperature sensors (Zone 1 room, DHW tank, WiFi RSSI) ✓
- Telemetry sensors (6 flow/return temperatures) ✓
- Energy monitoring* (consumed, produced, COP) ✓
- Operation status monitoring ✓
- Zone 2 support (auto-detected when device has `hasZone2=true`)

*Feature availability depends on device capabilities - see README.md for details

### Tested Models

| Model                                           | Controller   | Features                                 | Status                               |
| ----------------------------------------------- | ------------ | ---------------------------------------- | ------------------------------------ |
| Ecodan                                          | ERSC-VM2D    | Full features (heating, cooling, energy) | ✅ Tested on real hardware           |
| Ecodan Hydrokit                                 | EHSCVM2D     | Heating only (no cooling, no energy)     | ✅ Tested on real hardware           |
| Ecodan ERST30D-VM2ED (outdoor unit SUZ-SWM60VA) | Not reported | Zone 1 and hot water                     | ✅ Reported working by a user (#455) |

> **Note:** Feature availability auto-detected via device capabilities. See README.md ATW section for complete details.

**Call for testers:** If you have an Ecodan heat pump (any model) and can help test, see [Discussion #26](https://github.com/andrew-blake/melcloudhome/discussions/26).

---

## Contributing Tested Hardware

Contributions to expand this list are very welcome!

### For ATA (Air-to-Air) Systems

Please include:

1. **Indoor unit model** (e.g. `MSZ-AY25VGK2`)
2. **WiFi adapter** (e.g. `MAC-597`)
3. **Type** (Wall split, Ducted, Console)
4. **Notable quirks** (if any): Energy tracking, multi-split behavior, missing features

**Example:**

```markdown
| MSZ-AY25VGK2 | MAC-597 | Wall split | Energy tracking works |
```

### For ATW (Air-to-Water) Heat Pumps

Please include:

1. **Heat pump model** (e.g. `EHSCVM2D Hydrokit`)
2. **Configuration** (Zone 1 only, Zone 1 + 2, DHW support)
3. **Test results**: What works, what doesn't, any issues encountered
4. **Diagnostics**: Include `ftc_model` value from entity attributes (for our records)

**Example:**

```markdown
| EHSCVM2D Hydrokit | Zone 1 + DHW working, no issues found (ftc_model=3) |
```

> **Important:** For ATW systems, please test thoroughly and report any issues. These systems control heating and hot water - safety is critical!

Thank you to everyone who helps confirm models and improve this list!
