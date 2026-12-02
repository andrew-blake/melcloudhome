"""VCR tests for ATA outdoor temperature (trendsummary) against real responses.

Recorded 2026-12-01 in trendsummary's current shape: one unit-local day per
request, naive noon bounds, PascalCase keys, and a synthetic final point
(ADR-031). VCR matches on the query, and the query names a date, so both tests
freeze the clock at the recording instant.

Recording VCR cassettes:
1. Set credentials: export MELCLOUD_USER=email MELCLOUD_PASSWORD=password
2. Delete existing cassette: rm tests/api/cassettes/test_*outdoor_temperature*.yaml
3. Set RECORDED_AT below to the recording time, then run:
   pytest tests/api/test_outdoor_temperature_vcr.py --record-mode=once
4. Check the new cassettes are scrubbed before committing.

Reference: docs/testing-best-practices.md
"""

from datetime import datetime, timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

import pytest
from freezegun import freeze_time

from custom_components.melcloudhome.api.const_shared import API_REPORT_TRENDSUMMARY
from custom_components.melcloudhome.api.parsing import get_key

if TYPE_CHECKING:
    from custom_components.melcloudhome.api.client import MELCloudHomeClient
    from custom_components.melcloudhome.api.models_ata import AirToAirUnit

RECORDED_AT = "2026-12-01T19:15:00Z"


async def _first_ata_unit(client: "MELCloudHomeClient") -> "AirToAirUnit":
    context = await client.get_user_context()
    for building in context.buildings:
        for unit in building.air_to_air_units:
            return unit
    pytest.skip("No ATA units found")
    raise AssertionError  # unreachable: pytest.skip raises


def _not_on_the_hour(stamp: datetime) -> bool:
    return (stamp.minute, stamp.second, stamp.microsecond) != (0, 0, 0)


@freeze_time(RECORDED_AT, real_asyncio=True)
@pytest.mark.vcr()
@pytest.mark.asyncio
async def test_get_outdoor_temperature(
    authenticated_client: "MELCloudHomeClient",
) -> None:
    """A real response yields a genuine reading, not a carry-forward or echo."""
    unit = await _first_ata_unit(authenticated_client)
    tz = ZoneInfo(unit.time_zone or "UTC")

    reading = await authenticated_client.get_outdoor_temperature(unit.id, tz)

    assert reading is not None
    assert -50.0 <= reading.value <= 50.0
    assert _not_on_the_hour(reading.recorded_at.astimezone(tz))


@freeze_time(RECORDED_AT, real_asyncio=True)
@pytest.mark.vcr()
@pytest.mark.asyncio
async def test_trendsummary_yesterday_response_shape(
    authenticated_client: "MELCloudHomeClient",
) -> None:
    """Yesterday's whole day comes back; its final point is never the reading.

    The client only asks for yesterday when today has no genuine reading, so
    the request is made explicitly here to keep a recording of that shape.
    """
    unit = await _first_ata_unit(authenticated_client)
    tz = ZoneInfo(unit.time_zone or "UTC")
    yesterday = datetime.now(tz).date() - timedelta(days=1)

    params = authenticated_client._trendsummary_day_params(unit.id, yesterday)
    response = await authenticated_client._api_request(
        "GET", API_REPORT_TRENDSUMMARY, params=params
    )

    assert response is not None
    report = response[0] if isinstance(response, list) else response
    assert str(get_key(report, "from")).startswith(f"{yesterday.isoformat()}T00:00:00")
    outdoor = next(
        get_key(d, "data")
        for d in get_key(report, "datasets")
        if "OUTDOOR_TEMPERATURE" in get_key(d, "label")
    )
    final = datetime.fromisoformat(get_key(outdoor[-1], "x"))

    reading = authenticated_client._parse_outdoor_temp(response, tz, drop_final=True)

    assert reading is not None
    local = reading.recorded_at.astimezone(tz).replace(tzinfo=None)
    assert local != final
    assert _not_on_the_hour(local)
    assert local.date() == yesterday
