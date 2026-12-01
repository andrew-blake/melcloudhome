# ADR-022: A Reading Is a Value Plus the Time the Unit Recorded It

**Status:** Accepted
**Date:** 2026-08-21
**Amends:** [ADR-006](006-entity-description-pattern.md) (`value_fn` becomes optional, alongside a new `reading_fn`)

## Context

Most of this integration's data comes from the 60-second `/context` poll, which
the vendor serves as live state. A minority does not: ATW flow/return
temperatures come from `report/v1/internaltemperatures` on a 60-minute timer,
outdoor temperature from a report endpoint on a 30-minute timer, and energy
totals from hourly buckets on a 30-minute timer.

For those, a failed poll leaves the previous value in place. The tracker
returns without writing, the sensor keeps its state, and nothing distinguishes
that from a fresh reading of the same number. This is not hypothetical: the
telemetry endpoint these sensors were fed by failed for the majority of polling
rounds over multi-hour windows, leaving its sensors showing readings hours old
while appearing healthy. That endpoint is gone ([ADR-023](023-atw-water-temperatures-from-report.md)),
and the failure mode is not: a unit that stops uploading produces the same
frozen reading through any endpoint.

Home Assistant's own state timestamps cannot express it. `State` carries
`last_changed`, `last_updated` and `last_reported`. In
`StateMachine.async_set_internal` an identical rewrite takes the
`same_state and same_attr` branch, which advances only `last_reported` and
returns, so `last_changed` and `last_updated` sit at the last time the value or
the attributes actually changed. For a sensor whose reading is frozen those are
indistinguishable from a sensor whose reading is genuinely constant.

`last_reported` does advance on every rewrite, but it measures the integration's
write rather than the unit's reading, and it is **not readable from outside**:
that branch mutates `last_reported` on the existing `State` while invalidating
only `_cache["last_reported_timestamp"]`, and `State.json_fragment` is a
`cached_property` it never touches, so `/api/states` serves a stale value.
Verified against HA 2026.7.x by sampling the API twice across 95 seconds: no
sensor reported any timestamp movement. So neither an automation nor a
diagnostics dump can use it.

The concept was already shipped once, for ATA outdoor temperature (#173):
a `outdoor_temp_recorded_at` field beside the value, and a hand-rolled
`attributes_fn` lambda on each of the two sensor platforms exposing it as a
`last_reading` attribute. That single instance was smeared across six files,
and the other slow-cadence sensors had nothing.

## Decision

**A value that arrives with its own recording time is one object, not two
fields.**

```python
class Reading(NamedTuple):
    value: float
    recorded_at: datetime
```

It lives in `api/parsing.py` — the zero-dependency leaf both device model
modules already import from.

**Sensor descriptions declare `reading_fn` instead of `value_fn`** when their
data is reading-shaped. Exactly one of the two is set; a parametrized test over
`ATA_SENSOR_TYPES + ATW_SENSOR_TYPES` enforces that, rather than an
import-time assert that `-O` would strip and that would take the sensor
platform down if it ever fired. Both platforms route through
`sensor_native_value()` and `sensor_state_attributes()` in `helpers.py`, so
`last_reading` is implemented once.

**Provenance is surfaced as a `last_reading` state attribute**, ISO-8601, and
present-but-null when there is no reading yet. Companion
`SensorDeviceClass.TIMESTAMP` entities were rejected: natively graphable, but
they would roughly double the ATW sensor count for a diagnostic. If staleness ever
becomes a user-facing feature, the better shape is one
`EntityCategory.DIAGNOSTIC` "oldest reading age" sensor per device — one entity
per device rather than one per reading. This ADR produces the data that would
make that small; it does not build it.

**Energy sensors are out of scope.** Their upstream timestamps are hour-bucket
keys that only advance when consumption does, so a `last_reading` derived from
them reports an idle unit as a failing poll. Provenance for energy would have to
be stamped from the fetch instead (see PR #270, closed).

**A datapoint that cannot be parsed is skipped.** Its stamp or value is
unusable, so it contributes nothing; if no datapoint in the window parses, the
sensor keeps its previous reading, the same outcome as a failed poll.

**The newest datapoint is chosen by its own timestamp, not by position.** Every
observed response is in ascending order, but once the stamp is user-visible an
out-of-order response would make it travel backwards.

## What `last_reading` Buys

An unchanging value has two causes the entity state cannot currently separate:
the reading really is constant, or the poll stopped succeeding and the old value
is being re-presented. `last_reading` separates them.

See the table in [docs/entities.md](../entities.md) for how to read the attribute
alongside the value.

Identifying a placeholder takes the value as well. The vendor serves its constant
`25` for absent hardware with fresh, advancing datapoints, which by timestamp
looks like a steady circuit. The capability gating in #266 handles that case and
stands independently of this change.

## Timezone

Report timestamps are naive wall-clock times in the **unit's own timezone**, which
`/context` reports per unit as an IANA name (`timeZone`, e.g. `Europe/Stockholm`).
`parse_api_timestamp` converts them to UTC using that zone. `_report_params` sends
a UTC window whose bounds end in `Z`; the explicit offset makes the server convert
them to the unit's local time. ATA `trendsummary` is the exception: its request
names one unit-local day with bounds that carry no `Z`
([ADR-031](031-trendsummary-one-local-day.md)). The stamps carry 9 fractional digits
(`2026-01-14 12:48:44.047000000`), which `datetime.fromisoformat` parses as-is from
Python 3.11, so no truncation guard is needed.

This matters twice over. The server compares the naive `from`/`to` strings it
receives against locally-stamped rows, so a naive UTC window silently drops the most
recent offset-hours of data; and a local stamp read as UTC computes an age that
is offset-hours too young. Together they made a reading at least offset-hours old
present as current — the exact failure this ADR exists to prevent.

Measured 2026-08-24 by pushing `to` into the UTC future: on `internaltemperatures`
and `trendsummary` alike, shifting by exactly the unit's offset reached the present
and no further. Corroborated by the vendor web app, whose own `to`-echo and chart
tooltip are both in unit-local time, and by triangulating a zone-1 setpoint change
against Home Assistant's own `/context` history, which is HA-stamped and therefore
independent.

This resolves the caveat this section previously carried, and two independent
faults invalidate the old evidence. That evidence was a `return_temperature`
datapoint sitting 76 seconds inside a UTC-based query window.

First, the datapoint it measured was `data[-1]`, which #224 later established is
the server echoing the query's own `to` parameter back. Matching that
against the request clock tests the timezone of *our request*, not of the data —
it would sit just inside the window whatever zone the unit was in.

Second, even a genuine datapoint would not have separated the two cases here. As
the caveat itself said, a device at any non-zero offset would have led or trailed
by far more, leaving a genuinely UTC+0 device indistinguishable — and that is what
this was. The VCR account's units report `Europe/London`, `Europe/Skopje` and
`Europe/Stockholm`, and the stamps above are from mid-January, when `Europe/London`
is on GMT at offset 0. An offset-0 unit cannot show this bug, which is why
verification has to use a unit that is not on GMT.

## Consequences

- Reading-backed sensors gain a `last_reading` attribute; nothing gains or
  loses an entity, a unique_id, or a value. There is no statistics
  discontinuity.
- **Once `last_reading` advances, `same_attr` is false**, so a sensor whose
  value is unchanged fires `EVENT_STATE_CHANGED` instead of
  `EVENT_STATE_REPORTED` and its `last_updated` advances (`last_changed`
  correctly stays put). Automations triggering on these entities' state changes
  will fire on every poll that brings a newer stamp — including the
  placeholder case, where the value never moves. A *failed* poll writes
  nothing, so the attribute holds still and the fast path is preserved.
- The recorder stores a row per such poll per sensor, which at a 30-to-60
  minute cadence across a handful of sensors is negligible.
- `last_reading` is null until the first successful slow-cadence poll — up to
  60 minutes for ATW telemetry. Since [ADR-021](021-deferred-startup-fetch.md)
  the first fetch is off the setup path, so entities appear immediately with
  the attribute present and null.
- Nothing is persisted, so a downgrade leaves no artefacts; the attribute
  simply disappears.
- This makes staleness **visible**. It does not make stale sensors update, and
  it does not change `available` — a missing reading still reads `unknown` per
  [ADR-020](020-unknown-for-missing-readings.md).
