"""Tests for outdoor temperature API client methods."""

from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from freezegun import freeze_time

from custom_components.melcloudhome.api.client import MELCloudHomeClient
from custom_components.melcloudhome.api.exceptions import ServiceUnavailableError
from custom_components.melcloudhome.api.parsing import get_key, parse_api_timestamp


class TestParseOutdoorTemp:
    """Tests for _parse_outdoor_temp method.

    Real trendsummary responses mix genuine unit readings with synthetic chart
    points the server appends: hourly repeats of the last value (08:00:00,
    09:00:00) and a final point stamped with the response's top-level "to".
    Every real response carries that "to", so these fixtures do too.
    """

    def test_parse_outdoor_temperature_success(self):
        """Test parsing returns the latest genuine reading."""
        client = MELCloudHomeClient()
        response = {
            "to": "2026-02-03T12:30:00",
            "datasets": [
                {
                    "label": "REPORT.TREND_SUMMARY_REPORT.DATASET.LABELS.ROOM_TEMPERATURE",
                    "data": [{"x": "2026-02-03T12:00:00", "y": 20.5}],
                },
                {
                    "label": "REPORT.TREND_SUMMARY_REPORT.DATASET.LABELS.OUTDOOR_TEMPERATURE",
                    "data": [
                        {"x": "2026-02-03T11:00:23", "y": 11.0},
                        {"x": "2026-02-03T12:00:23", "y": 12.0},
                    ],
                },
            ],
        }

        result = client._parse_outdoor_temp(response)

        assert result == (12.0, datetime(2026, 2, 3, 12, 0, 23, tzinfo=UTC))  # Latest

    def test_parse_outdoor_temperature_skips_synthetic_points(self):
        """Synthetic points (second-aligned padding and the to-echo) are skipped.

        Mirrors a real prod response: genuine readings at 07:14:23/07:15:24,
        then hour-aligned padding repeating the last value, then a final point
        stamped with the query's truncated "to" time.
        """
        client = MELCloudHomeClient()
        response = {
            "datasets": [
                {
                    "label": "REPORT.TREND_SUMMARY_REPORT.DATASET.LABELS.OUTDOOR_TEMPERATURE",
                    "data": [
                        {"x": "2026-07-28T07:14:23", "y": 25.0},
                        {"x": "2026-07-28T07:15:24", "y": 26.0},
                        {"x": "2026-07-28T08:00:00", "y": 26.0},
                        {"x": "2026-07-28T09:00:00", "y": 26.0},
                        {"x": "2026-07-28T09:02:00", "y": 26.0},
                    ],
                }
            ]
        }

        result = client._parse_outdoor_temp(response)

        assert result == (26.0, datetime(2026, 7, 28, 7, 15, 24, tzinfo=UTC))

    def test_parse_outdoor_temperature_null_value_falls_back(self):
        """A genuine-looking point with a null value falls back to older readings."""
        client = MELCloudHomeClient()
        response = {
            "datasets": [
                {
                    "label": "REPORT.TREND_SUMMARY_REPORT.DATASET.LABELS.OUTDOOR_TEMPERATURE",
                    "data": [
                        {"x": "2026-07-28T07:14:23", "y": 25.0},
                        {"x": "2026-07-28T07:15:24", "y": None},
                    ],
                }
            ]
        }

        result = client._parse_outdoor_temp(response)

        assert result == (25.0, datetime(2026, 7, 28, 7, 14, 23, tzinfo=UTC))

    def test_parse_outdoor_temperature_only_synthetic_points(self):
        """A response containing only synthetic points has no genuine reading."""
        client = MELCloudHomeClient()
        response = {
            "datasets": [
                {
                    "label": "REPORT.TREND_SUMMARY_REPORT.DATASET.LABELS.OUTDOOR_TEMPERATURE",
                    "data": [
                        {"x": "2026-07-28T08:00:00", "y": 26.0},
                        {"x": "2026-07-28T09:00:00", "y": 26.0},
                    ],
                }
            ]
        }

        result = client._parse_outdoor_temp(response)

        assert result is None

    def test_parse_outdoor_temperature_missing_dataset(self):
        """Test when outdoor temperature dataset is missing."""
        client = MELCloudHomeClient()
        response = {
            "datasets": [
                {
                    "label": "REPORT.TREND_SUMMARY_REPORT.DATASET.LABELS.ROOM_TEMPERATURE",
                    "data": [{"x": "2026-02-03T12:00:00", "y": 20.5}],
                }
            ]
        }

        result = client._parse_outdoor_temp(response)

        assert result is None

    def test_parse_outdoor_temperature_empty_data(self):
        """Test when outdoor temperature dataset exists but data array empty."""
        client = MELCloudHomeClient()
        response = {
            "datasets": [
                {
                    "label": "REPORT.TREND_SUMMARY_REPORT.DATASET.LABELS.OUTDOOR_TEMPERATURE",
                    "data": [],
                }
            ]
        }

        result = client._parse_outdoor_temp(response)

        assert result is None

    def test_parse_outdoor_temperature_list_wrapped(self):
        """Test parsing when mobile BFF wraps response in a list."""
        client = MELCloudHomeClient()
        response = [
            {
                "to": "2026-04-12T20:30:00",
                "datasets": [
                    {
                        "label": "REPORT.TREND_SUMMARY_REPORT.DATASET.LABELS.OUTDOOR_TEMPERATURE",
                        "data": [{"x": "2026-04-12T20:00:41", "y": 14.5}],
                    }
                ],
            }
        ]

        result = client._parse_outdoor_temp(response)

        assert result == (14.5, datetime(2026, 4, 12, 20, 0, 41, tzinfo=UTC))

    def test_parse_outdoor_temperature_malformed(self):
        """Test with malformed response structure."""
        client = MELCloudHomeClient()
        response: dict[str, Any] = {}

        result = client._parse_outdoor_temp(response)

        assert result is None


OUTDOOR_LABEL = "REPORT.TREND_SUMMARY_REPORT.DATASET.LABELS.OUTDOOR_TEMPERATURE"


def _pascal_report(points: list[dict[str, Any]], frm: str, to: str) -> list:
    """Trendsummary body in the shape the mobile API returns since 2026-11-30."""
    return [
        {
            "ReportPeriod": 0,
            "From": frm,
            "To": to,
            "Datasets": [
                {"Id": "room_temperature", "Label": "x.ROOM_TEMPERATURE", "Data": []},
                {"Id": "outside_temperature", "Label": OUTDOOR_LABEL, "Data": points},
            ],
        }
    ]


# Today's response, fetched 17:46 unit-local: two genuine readings, hourly
# carry-forwards, and a final "now" echo that is NOT the top-level To.
TODAY_POINTS = [
    {"X": "2026-12-01T05:29:14.325", "Y": 13},
    {"X": "2026-12-01T05:30:14.324", "Y": 12},
    {"X": "2026-12-01T17:00:00", "Y": 12},
    {"X": "2026-12-01T17:46:43.3116483", "Y": 12},
]


class TestParseTrendsummaryCurrentShape:
    """trendsummary since 2026-11-30: PascalCase keys, final point synthetic."""

    def test_pascal_case_today_response_drops_now_echo(self):
        response = _pascal_report(
            TODAY_POINTS, "2026-12-01T00:00:00", "2026-12-02T00:00:00"
        )
        reading = MELCloudHomeClient()._parse_outdoor_temp(
            response, UTC, drop_final=True
        )
        assert reading == (12.0, datetime(2026, 12, 1, 5, 30, 14, 324000, tzinfo=UTC))

    def test_stamps_are_read_in_the_units_zone(self):
        response = _pascal_report(
            TODAY_POINTS, "2026-12-01T00:00:00", "2026-12-02T00:00:00"
        )
        reading = MELCloudHomeClient()._parse_outdoor_temp(
            response, ZoneInfo("Europe/Helsinki"), drop_final=True
        )
        assert reading is not None
        assert reading.recorded_at == datetime(
            2026, 12, 1, 3, 30, 14, 324000, tzinfo=UTC
        )

    def test_pascal_case_past_day_drops_next_midnight(self):
        # Shape of a past day: final point == To == the next midnight.
        points = [
            {"X": "2026-11-27T05:15:30.451", "Y": 3},
            {"X": "2026-11-27T05:21:30.84", "Y": 2},
            {"X": "2026-11-27T23:00:00", "Y": 2},
            {"X": "2026-11-28T00:00:00", "Y": 2},
        ]
        response = _pascal_report(points, "2026-11-27T00:00:00", "2026-11-28T00:00:00")
        reading = MELCloudHomeClient()._parse_outdoor_temp(
            response, UTC, drop_final=True
        )
        assert reading == (2.0, datetime(2026, 11, 27, 5, 21, 30, 840000, tzinfo=UTC))

    def test_camel_case_response_parses_identically_with_drop_final(self):
        # The casing change rolled out unevenly (home-assistant/core#195735).
        response = [
            {
                "from": "2026-12-01T00:00:00",
                "to": "2026-12-02T00:00:00",
                "datasets": [
                    {
                        "label": OUTDOOR_LABEL,
                        "data": [{"x": p["X"], "y": p["Y"]} for p in TODAY_POINTS],
                    }
                ],
            }
        ]
        reading = MELCloudHomeClient()._parse_outdoor_temp(
            response, UTC, drop_final=True
        )
        assert reading == (12.0, datetime(2026, 12, 1, 5, 30, 14, 324000, tzinfo=UTC))

    def test_now_echo_alone_is_not_a_reading(self):
        points = [
            {"X": "2026-12-01T17:00:00", "Y": 12},
            {"X": "2026-12-01T17:46:43.3116483", "Y": 12},
        ]
        response = _pascal_report(points, "2026-12-01T00:00:00", "2026-12-02T00:00:00")
        assert (
            MELCloudHomeClient()._parse_outdoor_temp(response, UTC, drop_final=True)
            is None
        )

    def test_empty_outdoor_series_returns_none(self):
        response = _pascal_report([], "2026-12-01T00:00:00", "2026-12-02T00:00:00")
        assert (
            MELCloudHomeClient()._parse_outdoor_temp(response, UTC, drop_final=True)
            is None
        )


def test_atw_comfort_graph_pascal_case_points_parse_like_camel_case() -> None:
    # If comfort-graph gets trendsummary's PascalCase change, ATW must keep
    # reading: same points, same to-echo rule (ADR-029), only the casing differs.
    response = {
        "To": "2026-12-01T18:00:00",
        "Datasets": [
            {
                "Label": OUTDOOR_LABEL,
                "Data": [
                    {"X": "2026-12-01T17:12:26", "Y": 6.5},
                    {"X": "2026-12-01T18:00:00", "Y": 6.5},
                ],
            }
        ],
    }
    reading = MELCloudHomeClient()._parse_outdoor_temp(response, UTC)
    assert reading == (6.5, datetime(2026, 12, 1, 17, 12, 26, tzinfo=UTC))


def test_get_key_is_case_insensitive() -> None:
    assert get_key({"Datasets": 1}, "datasets") == 1
    assert get_key({"datasets": 1}, "Datasets") == 1
    assert get_key({}, "x") is None
    assert get_key(None, "x") is None


def _day(day: str, points: list[dict[str, Any]]) -> list:
    nxt = (datetime.fromisoformat(day) + timedelta(days=1)).date().isoformat()
    return _pascal_report(points, f"{day}T00:00:00", f"{nxt}T00:00:00")


TODAY_WITH_READING = _day("2026-12-01", TODAY_POINTS)
TODAY_ECHO_ONLY = _day(
    "2026-12-01",
    [
        {"X": "2026-12-01T17:00:00", "Y": 12},
        {"X": "2026-12-01T17:46:43.3116483", "Y": 12},
    ],
)
YESTERDAY_WITH_READING = _day(
    "2026-11-30",
    [
        {"X": "2026-11-30T21:12:00.5", "Y": 9},
        {"X": "2026-11-30T23:00:00", "Y": 9},
        {"X": "2026-12-01T00:00:00", "Y": 9},
    ],
)


class TestGetOutdoorTemperatureDayWindow:
    """trendsummary returns the whole unit-local day naming `from` (ADR-031)."""

    @freeze_time("2026-12-01T18:00:00Z", real_asyncio=True)
    @pytest.mark.asyncio
    async def test_request_has_no_offset_and_is_hourly(self, mocker):
        client = MELCloudHomeClient()
        req = mocker.patch.object(
            client, "_api_request", return_value=TODAY_WITH_READING
        )
        result = await client.get_outdoor_temperature("u")
        req.assert_called_once()
        assert req.call_args.args[:2] == ("GET", "/report/v1/trendsummary")
        assert req.call_args.kwargs["params"] == {
            "unitId": "u",
            "period": "Hourly",
            "from": "2026-12-01T12:00:00.0000000",
            "to": "2026-12-01T13:00:00.0000000",
        }
        assert result == (12.0, datetime(2026, 12, 1, 5, 30, 14, 324000, tzinfo=UTC))

    @freeze_time("2026-12-01T22:30:00Z", real_asyncio=True)  # 00:30 12-02 Helsinki
    @pytest.mark.asyncio
    async def test_today_is_the_units_local_date(self, mocker):
        client = MELCloudHomeClient()
        req = mocker.patch.object(
            client, "_api_request", return_value=TODAY_WITH_READING
        )
        await client.get_outdoor_temperature("u", ZoneInfo("Europe/Helsinki"))
        assert req.call_args.kwargs["params"]["from"] == "2026-12-02T12:00:00.0000000"

    @freeze_time("2026-12-01T03:00:00Z", real_asyncio=True)  # 22:00 11-30 New York
    @pytest.mark.asyncio
    async def test_new_york_unit_uses_its_own_date(self, mocker):
        client = MELCloudHomeClient()
        req = mocker.patch.object(
            client, "_api_request", return_value=TODAY_WITH_READING
        )
        await client.get_outdoor_temperature("u", ZoneInfo("America/New_York"))
        assert req.call_args.kwargs["params"]["from"] == "2026-11-30T12:00:00.0000000"

    @freeze_time("2026-12-01T18:00:00Z", real_asyncio=True)
    @pytest.mark.asyncio
    async def test_idle_today_falls_back_to_yesterday(self, mocker):
        client = MELCloudHomeClient()
        req = mocker.patch.object(
            client,
            "_api_request",
            side_effect=[TODAY_ECHO_ONLY, YESTERDAY_WITH_READING],
        )
        result = await client.get_outdoor_temperature("u")
        assert req.call_count == 2
        assert req.call_args.kwargs["params"]["from"] == "2026-11-30T12:00:00.0000000"
        assert result == (9.0, datetime(2026, 11, 30, 21, 12, 0, 500000, tzinfo=UTC))

    @freeze_time("2026-03-30T00:30:00+01:00", real_asyncio=True)
    @pytest.mark.asyncio
    async def test_yesterday_is_the_previous_date_after_a_short_day(self, mocker):
        # 00:30 BST on the day after the spring-forward: 03-29 was 23 hours
        # long, so "now minus 24 h" would name 03-28.
        client = MELCloudHomeClient()
        req = mocker.patch.object(
            client,
            "_api_request",
            side_effect=[TODAY_ECHO_ONLY, YESTERDAY_WITH_READING],
        )
        await client.get_outdoor_temperature("u", ZoneInfo("Europe/London"))
        requested = [c.kwargs["params"]["from"] for c in req.call_args_list]
        assert requested == [
            "2026-03-30T12:00:00.0000000",
            "2026-03-29T12:00:00.0000000",
        ]

    @pytest.mark.asyncio
    async def test_today_error_does_not_request_yesterday(self, mocker):
        client = MELCloudHomeClient()
        req = mocker.patch.object(
            client, "_api_request", side_effect=ServiceUnavailableError(500)
        )
        with pytest.raises(ServiceUnavailableError):
            await client.get_outdoor_temperature("u")
        assert req.call_count == 1

    @pytest.mark.asyncio
    async def test_yesterday_error_propagates(self, mocker):
        client = MELCloudHomeClient()
        req = mocker.patch.object(
            client,
            "_api_request",
            side_effect=[TODAY_ECHO_ONLY, ServiceUnavailableError(500)],
        )
        with pytest.raises(ServiceUnavailableError):
            await client.get_outdoor_temperature("u")
        assert req.call_count == 2

    @pytest.mark.asyncio
    async def test_both_days_empty_returns_none(self, mocker):
        client = MELCloudHomeClient()
        req = mocker.patch.object(
            client, "_api_request", side_effect=[TODAY_ECHO_ONLY, TODAY_ECHO_ONLY]
        )
        assert await client.get_outdoor_temperature("u") is None
        assert req.call_count == 2


@pytest.mark.asyncio
async def test_get_outdoor_temperature_api_returns_none(mocker):
    """Test when API returns None."""
    client = MELCloudHomeClient()

    # Mock _api_request to return None
    mocker.patch.object(client, "_api_request", return_value=None)

    result = await client.get_outdoor_temperature("test-unit-id")

    assert result is None


@pytest.mark.asyncio
async def test_get_outdoor_temperature_propagates_exceptions(mocker):
    """Errors propagate to the caller rather than being swallowed to (None,
    None) - the coordinator needs to see them to distinguish "endpoint
    failing" from "no genuine reading yet" (both would otherwise look
    identical, undermining any diagnostic signal for issue #251-style bugs).
    The coordinator's own per-unit exception isolation (_poll_outdoor_temperature)
    is what keeps this from destabilizing the overall update.
    """
    client = MELCloudHomeClient()

    mocker.patch.object(client, "_api_request", side_effect=ValueError("API error"))

    with pytest.raises(ValueError, match="API error"):
        await client.get_outdoor_temperature("test-unit-id")


@freeze_time("2026-08-17 09:30:00", real_asyncio=True)
@pytest.mark.asyncio
async def test_get_atw_outdoor_temperature_calls_api_correctly(mocker):
    """Test that get_atw_outdoor_temperature queries Hourly with a 24h window."""
    client = MELCloudHomeClient()

    mock_request = mocker.patch.object(
        client,
        "_api_request",
        return_value={
            "to": "2026-08-17T09:30:00",
            "datasets": [
                {
                    "label": "REPORT.TREND_SUMMARY_REPORT.DATASET.LABELS.OUTDOOR_TEMPERATURE",
                    "data": [{"x": "2026-08-17T09:00:23", "y": 16.0}],
                }
            ],
        },
    )

    result = await client.get_atw_outdoor_temperature("test-atw-unit-id")

    mock_request.assert_called_once()
    call_args = mock_request.call_args
    assert call_args[0][0] == "GET"
    assert call_args[0][1] == "/report/v1/comfort-graph"

    params = call_args[1]["params"]
    assert params["unitId"] == "test-atw-unit-id"
    assert params["period"] == "Hourly"
    to_dt = datetime.strptime(params["to"], "%Y-%m-%dT%H:%M:%S.0000000Z").replace(
        tzinfo=UTC
    )
    from_dt = datetime.strptime(params["from"], "%Y-%m-%dT%H:%M:%S.0000000Z").replace(
        tzinfo=UTC
    )
    assert to_dt == datetime(2026, 8, 17, 9, 30, 0, tzinfo=UTC)
    # 24h window: comfort-graph's Hourly period hard-fails past ~4 days back
    assert to_dt - from_dt == timedelta(hours=24)

    assert result == (16.0, datetime(2026, 8, 17, 9, 0, 23, tzinfo=UTC))


@pytest.mark.asyncio
async def test_get_atw_outdoor_temperature_propagates_exceptions(mocker):
    """Same propagation contract as get_outdoor_temperature - see that test."""
    client = MELCloudHomeClient()

    mocker.patch.object(client, "_api_request", side_effect=ValueError("API error"))

    with pytest.raises(ValueError, match="API error"):
        await client.get_atw_outdoor_temperature("test-atw-unit-id")


def test_parse_api_timestamp_fills_in_utc_when_naive() -> None:
    """Every stamp MELCloud has ever sent is naive and means UTC."""
    parsed = parse_api_timestamp("2026-01-14T12:48:44")

    assert parsed == datetime(2026, 1, 14, 12, 48, 44, tzinfo=UTC)


def test_parse_api_timestamp_converts_an_existing_offset() -> None:
    """An offset that does arrive is converted, not overwritten.

    Overwriting would shift a user-visible last_reading by the offset, so the
    two spellings of the same instant must agree.
    """
    assert parse_api_timestamp("2026-01-14T13:48:44+01:00") == parse_api_timestamp(
        "2026-01-14T12:48:44"
    )
