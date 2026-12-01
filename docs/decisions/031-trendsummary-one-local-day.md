# ADR-031: A Trendsummary Request Names One Unit-Local Day

**Status:** Accepted
**Date:** 2026-12-01
**Amends:** [ADR-022](022-reading-provenance.md) (its Timezone section: `trendsummary` bounds carry no `Z`), [ADR-029](029-synthetic-report-points-by-shape.md) (`trendsummary` drops its final point by position)
**Relates to:** [ADR-027](027-atw-energy-from-combined-energy.md) (the single-local-day request pattern), [ADR-021](021-deferred-startup-fetch.md) (the per-restart call count), [ADR-020](020-unknown-for-missing-readings.md) (a missing reading keeps the previous value)
**Decision Makers:** @andrew-blake

## Context

ATA outdoor temperature is read from `GET /report/v1/trendsummary`. The client sent one request per unit covering the last 48 hours, with UTC bounds ending in `Z` (`_report_params`, ADR-022), and it picked the newest genuine reading by ADR-029's shape rule.

The endpoint's behaviour then changed. Issue #423 reported the result: ATA outdoor temperature sensors stopped updating, and each poll logged a warning for every ATA unit. Three faults combined:

- A bound with an offset made the server answer HTTP 500.
- When a request did return 200, the keys were PascalCase. `_parse_outdoor_temp` read lowercase keys and found no dataset.
- The 48-hour request returned a single day, the one two days back. Reading the new casing alone would have published a two-day-old reading.

The measurements behind this ADR were taken on the mobile API against `Europe/London` units. The public issue home-assistant/core#195735 adds a third-party sample from a unit at +02:00.

## Decision

### 1. A trendsummary request names one unit-local day

**The server returns the whole unit-local day that contains `from`.** The response starts at local 00:00 and runs up to now for today, or to the next midnight for a past day. The server ignores the hour in `from` and it ignores `to`. A request "from 12:00" still returns a reading taken at 05:30 that morning.

**`from` therefore only names the day.** No choice of hour widens or narrows the response.

**`from` is set to the day's local noon, because noon names the day safely.** Noon is 12 hours from either midnight, so the named day is the same whether the server reads the naive bound as unit-local time or as UTC. Take a unit at UTC-5 and a target day D:

| Bound sent         | Read as unit-local | Read as UTC                     |
| ------------------ | ------------------ | ------------------------------- |
| D 12:00 (noon)     | D 12:00, day D     | 07:00 local on day D            |
| D 00:00 (midnight) | D 00:00, day D     | 19:00 local on the day before D |

A midnight bound names the wrong day under the UTC reading. A noon bound names day D under both.

**The guarantee covers offsets under 12 hours.** At UTC+13, noon read as UTC falls at 01:00 on the next local day. That would be a day off only if the server read naive bounds as UTC. The evidence says it reads them as unit-local: ADR-022's measurement.

**The bounds carry no `Z` and no offset.** `_trendsummary_day_params` sends `from=<day>T12:00:00.0000000` and `to=<day>T13:00:00.0000000` with `period=Hourly`. Today's noon can lie in the future, and the server accepts it.

**The client chooses the day in the unit's zone.** Today is `datetime.now(tz).date()`. Yesterday is the previous calendar date. It is never "now minus 24 hours", which names the wrong date on the night after a 23-hour clock-change day.

### 2. Why the request takes this form

- **The response is a whole day and `to` is ignored.** Requests with `from` at 12:00, at 17:00 and at a future 22:00 all came back with `From` at 00:00. A window longer than a day returns no more data than a window inside the day.
- **A bound with an offset returns HTTP 500 on every uncached request.** The server caches a response per unit and day for at least 90 seconds, and the cache ignores the format of the bounds. Every `Z` request that missed the cache failed (15 of 15). Naive requests succeeded (17 of 17, 5 of them cold).
- **The keys are PascalCase on most accounts** (`Datasets`, `Label`, `Data`, `X`, `Y`, `From`, `To`). The rollout is uneven: in core#195735 one install received both casings at different times. On the `trendsummary` path, `get_key` therefore reads every key case-insensitively, including each point's `x` and `y`. The ATW `comfort-graph` path reads `datasets`, `label`, `data` and `to` case-insensitively and still reads each point's `x` and `y` in lowercase only, because the ATW responses have not changed casing.
- **`_report_params` is unchanged.** `comfort-graph` and `internaltemperatures` still work with a UTC window whose bounds end in `Z`.

### 3. The final point is dropped by position, for trendsummary only

Every measured response in the new shape ends each dataset in a synthetic point:

- **Today's response ends in a "now" echo.** It is stamped at fetch time with 7 fractional digits (for example `19:13:56.0274407`) and it does not equal the response's `To`, which is the next midnight. Measured 8 times here and 3 times in core#195735, where the echo of the +02:00 unit was stamped in unit-local time.
- **A past day's response ends on the next midnight**, which equals `To`. Measured 6 times.

ADR-029's `to` match does not catch the "now" echo, so the ATA caller passes `drop_final=True` to `_parse_outdoor_temp`. The final point is dropped by position and the on-the-hour rule applies to the rest. An empty series yields no reading.

ADR-029 is unchanged for the ATW callers. Their responses still end exactly on `to`.

### 4. Today first, then yesterday only when today holds no genuine reading

Each request is a single local day, following ADR-027's day pattern. A unit uploads outdoor temperature only while it runs, so an idle unit's newest reading can be from the day before (#111).

If either call fails, the error is raised and the poll records it. A failure therefore stays distinguishable from "no reading" (#251). ADR-027 skips a failed day and carries on with the other one. Here a failed call leaves nothing to carry on to.

There is no third day.

## Consequences

- **Up to two calls per ATA unit per 30-minute poll.** An idle unit costs two on every poll. A unit without an outdoor sensor never returns a genuine reading, so it costs two calls on every poll, which is one more than the single call such a unit already cost per poll. Skipping yesterday's call when today's response has no outdoor dataset was considered and left out, because no response from a sensorless unit has been measured. ADR-021's per-restart count of one `trendsummary` call per ATA unit becomes up to two.
- **The reach is 24 to 48 hours, depending on the time of day.** It runs back to yesterday's local midnight. A unit idle since before then yields no reading: the sensor keeps its previous value and `last_reading` shows its age (ADR-020, ADR-022).
- **If the server stops appending the echo, the sensor runs one reading behind.** The newest genuine reading would be dropped as the final point. A test pins today's shape, so a change shows up when a new cassette is recorded.
- **The unit's zone is on the request path for this endpoint.** A unit with no `timeZone` falls back to UTC (`resolve_unit_timezone`), so the client names the UTC date. For a unit east of UTC, that is the previous local day for the first offset-hours after local midnight. In that window the sensor shows yesterday's newest reading, and it corrects itself afterwards. No zoneless ATA unit has been seen, and no new warning is logged for one.
- **`_report_params` keeps `Z` for every other report endpoint it serves.** `_get_report_outdoor_temperature` now serves the ATW caller only.
- **What would revisit it:** a response that ends on a genuine reading, or evidence that the server reads naive bounds as UTC for a unit 12 or more hours from UTC.
