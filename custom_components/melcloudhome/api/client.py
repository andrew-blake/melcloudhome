"""MELCloud Home API client.

Provides unified API access using the Facade pattern:
- Shared authentication and HTTP request handling
- Device-specific control via composed clients (self.ata, self.atw)
- Shared energy tracking and user context methods
"""

import asyncio
import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Any

import aiohttp

from .auth import MELCloudHomeAuth
from .client_ata import ATAControlClient
from .client_atw import ATWControlClient
from .const_shared import (
    API_FIELD_MEASURE_DATA,
    API_FIELD_VALUE,
    API_FIELD_VALUES,
    API_REPORT_COMFORT_GRAPH,
    API_REPORT_INTERNAL_TEMPERATURES,
    API_REPORT_TRENDSUMMARY,
    API_TELEMETRY_ACTUAL,
    API_TELEMETRY_ENERGY,
    API_USER_CONTEXT,
    BASE_URL,
    MOCK_BASE_URL,
    MOCK_WS_HASH_URL,
    MOCK_WS_HOST,
    REPORT_TIMESTAMP_FORMAT,
    USER_AGENT,
    WS_HASH_URL,
    WS_HOST,
)
from .exceptions import ApiError, AuthenticationError, ServiceUnavailableError
from .models import UserContext
from .pacing import RequestPacer
from .parsing import Reading, get_key, parse_api_timestamp

_LOGGER = logging.getLogger(__name__)


class MELCloudHomeClient:
    """Client for MELCloud Home API."""

    def __init__(
        self,
        debug_mode: bool = False,
        request_pacer: RequestPacer | None = None,
    ) -> None:
        """Initialize the client.

        Args:
            debug_mode: If True, use mock server at http://melcloud-mock:8080
            request_pacer: Optional RequestPacer instance (for testing)
        """
        self._debug_mode = debug_mode
        self._base_url = MOCK_BASE_URL if debug_mode else BASE_URL
        self._ws_hash_url = MOCK_WS_HASH_URL if debug_mode else WS_HASH_URL
        self._ws_host = MOCK_WS_HOST if debug_mode else WS_HOST
        self._user_context: UserContext | None = None
        self._on_tokens_refreshed: Callable[[], None] | None = None
        self._refresh_lock = asyncio.Lock()

        # Request pacing to prevent rate limiting (shared across all requests)
        self._request_pacer = request_pacer or RequestPacer()

        # Auth needs RequestPacer to prevent rate limiting during login
        self._auth = MELCloudHomeAuth(
            debug_mode=debug_mode, request_pacer=self._request_pacer
        )

        # Composition: Delegate ATA and ATW control to specialized clients
        self.ata = ATAControlClient(self)
        self.atw = ATWControlClient(self)

        if debug_mode:
            _LOGGER.info(
                "🔧 Debug mode enabled - using mock server at %s", self._base_url
            )

    async def login(self, username: str, password: str) -> bool:
        """
        Authenticate with MELCloud Home.

        Args:
            username: Email address
            password: Password

        Returns:
            True if authentication successful

        Raises:
            AuthenticationError: If authentication fails
        """
        return await self._auth.login(username, password)

    async def logout(self) -> None:
        """Logout and clean up session."""
        await self._auth.logout()

    async def close(self) -> None:
        """Close client session."""
        await self._auth.close()

    @property
    def is_authenticated(self) -> bool:
        """Check if client is authenticated."""
        return self._auth.is_authenticated

    def restore_tokens(
        self,
        access_token: str | None,
        refresh_token: str | None,
        token_expiry: float,
    ) -> None:
        """Restore persisted token state."""
        self._auth.restore_tokens(access_token, refresh_token, token_expiry)

    def get_token_snapshot(self) -> dict[str, Any]:
        """Return current token state for persistence."""
        return self._auth.get_token_snapshot()

    @property
    def has_refresh_token(self) -> bool:
        """Check if a refresh token is available."""
        return self._auth.refresh_token is not None

    def set_on_tokens_refreshed(self, callback: Callable[[], None]) -> None:
        """Register callback for when tokens are refreshed proactively."""
        self._on_tokens_refreshed = callback

    async def refresh_access_token(self) -> bool:
        """Refresh the access token using stored refresh token."""
        return await self._auth.refresh_access_token()

    @property
    def ws_host(self) -> str:
        """WebSocket host for this client's mode (mock in debug mode)."""
        return self._ws_host

    async def async_ws_session(self) -> Any:
        """Return the authenticated aiohttp session (for the WebSocket).

        Shares the same session (and User-Agent) as REST requests.
        """
        return await self._auth.get_session()

    async def async_get_ws_hash(self) -> str:
        """Fetch a real-time WebSocket credential ("hash") for this account.

        Exchanges the mobile-BFF bearer for a ``{"hash", "userId"}`` document
        at the Lambda token endpoint, mirroring what the official app does.
        Refreshes the access token first if it is expired, so callers don't
        need to. Returns the ``hash`` used to open ``ws_host/?hash=<hash>``.

        Raises:
            AuthenticationError: if the endpoint rejects the bearer (401/403).
            ApiError: for any other non-200 response.
        """
        # Proactive refresh — same pattern as _api_request.
        if self._auth.is_token_expired and self._auth.refresh_token:
            async with self._refresh_lock:
                if self._auth.is_token_expired:
                    await self._auth.refresh_access_token()
                    if self._on_tokens_refreshed:
                        self._on_tokens_refreshed()

        session = await self._auth.get_session()
        headers = {"Authorization": f"Bearer {self._auth.access_token}"}
        async with session.get(self._ws_hash_url, headers=headers) as resp:
            if resp.status in (401, 403):
                raise AuthenticationError(
                    f"WebSocket token endpoint rejected credentials ({resp.status})"
                )
            if resp.status != 200:
                raise ApiError(f"WebSocket token endpoint returned {resp.status}")
            data = await resp.json()

        ws_hash = data.get("hash")
        if not ws_hash:
            raise ApiError("WebSocket token response missing 'hash'")
        return str(ws_hash)

    async def _refresh_expired_token(self) -> None:
        """Refresh the access token if it has expired.

        The lock prevents concurrent refreshes from racing on single-use
        refresh tokens.

        Raises:
            ApiError: On a network error
        """
        if self._auth.is_token_expired and self._auth.refresh_token:
            async with self._refresh_lock:
                # Double-check after acquiring lock — another request may have
                # already refreshed while we waited
                if self._auth.is_token_expired:
                    try:
                        await self._auth.refresh_access_token()
                        _LOGGER.debug("Proactive token refresh successful")
                        if self._on_tokens_refreshed:
                            self._on_tokens_refreshed()
                    except AuthenticationError:
                        _LOGGER.warning(
                            "Proactive token refresh failed, will retry via login"
                        )
                    except aiohttp.ClientError as err:
                        raise ApiError(f"Network error: {err}") from err

    async def _api_request(
        self,
        method: str,
        endpoint: str,
        **kwargs: Any,
    ) -> dict[str, Any] | None:
        """Make an API request.

        Args:
            method: HTTP method (GET, POST, PUT, DELETE)
            endpoint: API endpoint path (e.g., "/context")
            **kwargs: Additional arguments to pass to aiohttp request

        Returns:
            JSON response as dict, or None if 304 Not Modified

        Raises:
            AuthenticationError: If not authenticated
            ApiError: If API request fails
        """
        # BEFORE acquiring the pacer: refresh_access_token also acquires it, so
        # nesting would deadlock (asyncio.Lock is not reentrant).
        await self._refresh_expired_token()

        async with self._request_pacer:
            if not self._auth.is_authenticated:
                raise AuthenticationError("Not authenticated - call login() first")

            try:
                session = await self._auth.get_session()

                # Bearer auth headers (no CSRF, no referer needed)
                headers = kwargs.pop("headers", {})
                headers.setdefault("Accept", "application/json")
                headers.setdefault("User-Agent", USER_AGENT)
                if self._auth.access_token:
                    headers["Authorization"] = f"Bearer {self._auth.access_token}"

                url = f"{self._base_url}{endpoint}"

                _LOGGER.debug("API Request: %s %s", method, endpoint)
                if kwargs.get("json") is not None:
                    _LOGGER.debug("API Request payload: %s", kwargs["json"])

                async with session.request(
                    method, url, headers=headers, **kwargs
                ) as resp:
                    _LOGGER.debug(
                        "API Response: %s %s [%d]", method, endpoint, resp.status
                    )

                    # Handle 304 Not Modified (telemetry endpoints may return this)
                    if resp.status == 304:
                        _LOGGER.debug("API Response: 304 Not Modified - no new data")
                        return None

                    # Handle authentication errors
                    if resp.status == 401:
                        raise AuthenticationError(
                            "Session expired - please login again"
                        )

                    # Handle server errors (MELCloud outage)
                    if resp.status >= 500:
                        raise ServiceUnavailableError(resp.status)

                    # Handle other client errors
                    if resp.status >= 400:
                        try:
                            error_data = await resp.json(content_type=None)
                            error_msg = error_data.get("message", f"HTTP {resp.status}")
                        except Exception:
                            error_msg = f"HTTP {resp.status}"

                        raise ApiError(f"API request failed: {error_msg}")

                    # Parse and return JSON response
                    # Some endpoints (like control) return empty body
                    if resp.content_length == 0 or resp.content_type == "":
                        return {}

                    # content_type=None because mobile BFF returns text/plain
                    result: dict[str, Any] = await resp.json(content_type=None)
                    return result

            except aiohttp.ClientError as err:
                raise ApiError(f"Network error: {err}") from err

    async def get_user_context(self) -> UserContext:
        """
        Fetch user context (all buildings, devices, and state).

        This is the main endpoint that returns complete device state.

        Returns:
            UserContext with all buildings and devices

        Raises:
            AuthenticationError: If not authenticated
            ApiError: If API request fails
        """
        data = await self._api_request("GET", API_USER_CONTEXT)
        assert data is not None, "UserContext should never return None"  # noqa: S101 # assert guards internal invariant, not a security boundary
        self._user_context = UserContext.from_dict(data)
        return self._user_context

    async def get_unit_inventory(self) -> set[str]:
        """Fetch a fresh, complete inventory for registry removal decisions.

        Ordinary context parsing intentionally tolerates omitted lists. Here a
        missing list is not proof that its devices are gone; refuse incomplete
        responses. The expected keys are present in recorded /context responses,
        including the owned and shared building lists.
        """
        data = await self._api_request("GET", API_USER_CONTEXT)
        if not isinstance(data, dict):
            raise ApiError("Invalid unit inventory")

        unit_ids: set[str] = set()
        for building_key in ("buildings", "guestBuildings"):
            buildings = data.get(building_key)
            if not isinstance(buildings, list):
                raise ApiError("Incomplete building inventory")
            for building in buildings:
                if not isinstance(building, dict):
                    raise ApiError("Invalid building inventory")
                for unit_key in ("airToAirUnits", "airToWaterUnits"):
                    units = building.get(unit_key)
                    if not isinstance(units, list):
                        raise ApiError("Incomplete unit inventory")
                    for unit in units:
                        if not isinstance(unit, dict):
                            raise ApiError("Invalid unit inventory")
                        unit_id = unit.get("id")
                        if not isinstance(unit_id, str) or not unit_id:
                            raise ApiError("Invalid unit identifier in inventory")
                        unit_ids.add(unit_id)
        return unit_ids

    # =================================================================
    # Energy/Telemetry Methods (Shared)
    # =================================================================

    async def get_energy_data(
        self,
        unit_id: str,
        from_time: Any,  # datetime
        to_time: Any,  # datetime
        interval: str = "Hour",
    ) -> dict[str, Any] | None:
        """
        Get energy consumption data for a unit.

        Args:
            unit_id: Unit UUID
            from_time: Start time (UTC-aware datetime)
            to_time: End time (UTC-aware datetime)
            interval: Aggregation interval - "Hour", "Day", "Week", or "Month"

        Returns:
            Energy telemetry data, or None if no data available (304)

        Raises:
            AuthenticationError: If session expired
            ApiError: If API request fails
        """
        endpoint = API_TELEMETRY_ENERGY.format(unit_id=unit_id)
        params = {
            "from": from_time.strftime("%Y-%m-%d %H:%M"),
            "to": to_time.strftime("%Y-%m-%d %H:%M"),
            "interval": interval,
            "measure": "cumulative_energy_consumed_since_last_upload",
        }

        return await self._api_request(
            "GET",
            endpoint,
            params=params,
        )

    def _latest_genuine_reading(
        self, data: list[dict[str, Any]], tz: tzinfo = UTC, to: Any = None
    ) -> Reading | None:
        """Return the newest genuine reading in one report dataset's points.

        Report responses mix real unit readings with synthetic chart points:
        hourly carry-forward repeats stamped HH:00:00, and a final echo of the
        query's "to". Both are matched on the naive stamp as sent, in the unit's
        own time. The echo is matched against `to`, the response's top-level
        "to", which the server sends in that same local time; the request's own
        "to" is UTC and matches only on a UTC+0 unit (ADR-029).

        Seconds are not a signal. A unit's 2-minute upload phase drifts, and its
        genuine readings can sit on :00 seconds for hours (#394), which the old
        seconds == 0 rule (#224) threw away. The cost of the hour rule is a
        genuine reading landing exactly on HH:00:00, at most one an hour.

        Called without "to", the final point is treated as the echo. The ATA
        trendsummary caller does this on purpose, because its final point never
        equals the response's "To" (ADR-031). For the ATW callers it is a
        fallback: their responses carry "to", and publishing an echo as a fresh
        reading is the #224 failure, so losing one genuine point is the cheaper
        mistake.

        The newest reading is chosen by its own timestamp rather than by its
        position in the series. Responses arrive in ascending order, but
        last_reading is user-visible and an out-of-order response would send a
        timestamp backwards (ADR-022).

        An unparsable point costs that point only: the whole window is scanned,
        so one bad stamp would otherwise abort a measure for as long as it
        stayed in the lookback. Transport failures still raise from the caller,
        so a 500 stays distinguishable from "no reading" (issue #251).
        """
        if to is None and data:
            to = get_key(data[-1], "x")
        try:
            echo: datetime | None = datetime.fromisoformat(str(to)).replace(tzinfo=None)
        except ValueError:
            echo = None

        stamped: list[tuple[datetime, float]] = []

        for point in data:
            try:
                recorded_at = get_key(point, "x")
                value = get_key(point, "y")
                if recorded_at is None or value is None:
                    continue
                local = datetime.fromisoformat(str(recorded_at))
                if (
                    local.minute == local.second == 0
                    or local.replace(tzinfo=None) == echo
                ):
                    continue  # Synthetic chart point, not a unit reading
                timestamp = parse_api_timestamp(str(recorded_at), tz)
                stamped.append((timestamp, float(value)))
            except (AttributeError, TypeError, ValueError, OverflowError):
                # Log the whole point, not the offending field: repr escapes
                # control characters, so a hostile value cannot forge a log line.
                _LOGGER.debug("Skipping unparsable report point: %s", point)

        if not stamped:
            return None
        recorded_at_newest, value_newest = max(stamped)  # tuples sort by time first
        return Reading(value_newest, recorded_at_newest)

    def _parse_outdoor_temp(
        self,
        response: dict[str, Any] | list,
        tz: tzinfo = UTC,
        *,
        drop_final: bool = False,
    ) -> Reading | None:
        """Extract outdoor temperature and its timestamp from trendsummary response.

        Response format (mobile BFF wraps in a list):
        [
          {
            "datasets": [
              {
                "label": "REPORT.TREND_SUMMARY_REPORT.DATASET.LABELS.OUTDOOR_TEMPERATURE",
                "data": [{"x": "2026-01-12T20:00:00", "y": 11}, ...]
              }
            ]
          }
        ]

        The server appends synthetic chart points: hourly carry-forward
        repeats and an echo of the query's "to". _latest_genuine_reading holds
        the rule that separates those from real readings (ADR-029).

        trendsummary changed on 2026-11-30: keys are PascalCase ("Datasets",
        "Label", "Data", "X", "Y") on most accounts, and every dataset ends in
        a synthetic point that does NOT equal the response's "To": a "now" echo
        stamped at fetch time for today, or the next midnight for a past day.
        The ATA caller therefore passes drop_final=True, which drops the final
        point by position and keeps the on-the-hour rule for the rest (ADR-031).
        The ATW comfort-graph caller keeps ADR-029's "to" match. Every key,
        including each point's "x"/"y", is read case-insensitively on both
        paths, so ATW keeps reading if comfort-graph gets the same change.

        Args:
            response: Trendsummary API response (list or dict)
            tz: the unit's timezone, in which the naive stamps are read
            drop_final: drop each series' final point by position (ATA
                trendsummary, ADR-031) instead of matching it against "to"

        Returns:
            A Reading (temperature in Celsius, UTC-aware datetime of the
            reading), or None if the response holds no genuine reading. The
            timestamp lets consumers detect stale data: units stop uploading
            outdoor temperature while idle, so the latest reading can be
            hours old (issues #152, #171). The "x" timestamps are naive
            wall-clock times in the unit's own zone; pass `tz` so the returned
            Reading carries a real age (ADR-022).
        """
        # Mobile BFF wraps the report in a list
        report = response[0] if isinstance(response, list) and response else response
        for dataset in get_key(report, "datasets") or []:
            if "OUTDOOR_TEMPERATURE" not in (get_key(dataset, "label") or ""):
                continue
            # to=None makes _latest_genuine_reading treat the final point as
            # the echo, so it is dropped by position (empty series -> None).
            to = None if drop_final else get_key(report, "to")
            points = get_key(dataset, "data") or []
            return self._latest_genuine_reading(points, tz, to)
        return None  # No outdoor temp dataset found

    def _report_params(self, unit_id: str, lookback: timedelta) -> dict[str, str]:
        """Build the query for a /report/v1/ request over `lookback`.

        period=Hourly is the only period whose points carry genuine reading
        timestamps; Daily returns 30-minute bucket labels (issue #152). "to" is
        truncated to whole minutes, the only form whose echo has been measured;
        the echo itself is matched against the response's own "to" (see
        _latest_genuine_reading, ADR-029).

        The trailing "Z" is load-bearing. The server keeps each unit's points in
        the unit's OWN timezone and compares from/to against that local column.
        A value with no offset is taken as already-local, so the naive UTC window
        this used to send silently dropped the most recent offset-hours of data.
        An explicit offset makes the server convert instead. Measured 2026-08-24
        on all three report endpoints: appending "Z" moved the newest returned
        reading forward by exactly the unit's own offset, and returned 200 every
        time. trendsummary has since stopped accepting an offset (HTTP 500) and
        no longer uses this window: see get_outdoor_temperature and ADR-031.

        Do NOT "simplify" this to unit-local wall-clock time. That is what the
        vendor's own client sends, but it would put the unit's timezone on the
        request path, so a unit whose /context omits timeZone would get stale
        data instead of merely a mislabelled age.
        """
        now = datetime.now(UTC).replace(second=0, microsecond=0)
        return {
            "unitId": unit_id,
            "period": "Hourly",
            "from": (now - lookback).strftime(REPORT_TIMESTAMP_FORMAT),
            "to": now.strftime(REPORT_TIMESTAMP_FORMAT),
        }

    async def _get_report_outdoor_temperature(
        self,
        endpoint: str,
        unit_id: str,
        lookback: timedelta,
        log_label: str,
        tz: tzinfo = UTC,
    ) -> Reading | None:
        """Query a /report/v1/ endpoint over `lookback` and parse its outdoor reading.

        Serves get_atw_outdoor_temperature (comfort-graph) only. The ATA
        trendsummary request no longer fits this shape: it names one local day
        instead of a UTC window (see get_outdoor_temperature, ADR-031).

        Raises whatever _api_request/_parse_outdoor_temp raise - callers
        must handle failures. This is deliberate: a real error (e.g. a 500)
        must be distinguishable from a successful poll finding no genuine
        reading, so the coordinator can record it for diagnostics (issue
        #251) instead of both cases looking identically like "no data yet".
        """
        params = self._report_params(unit_id, lookback)

        response = await self._api_request("GET", endpoint, params=params)
        if response is None:
            _LOGGER.debug(
                "%s returned None for unit %s (from=%s, to=%s)",
                log_label,
                unit_id,
                params["from"],
                params["to"],
            )
            return None
        return self._parse_outdoor_temp(response, tz)

    @staticmethod
    def _trendsummary_day_params(unit_id: str, day: date) -> dict[str, str]:
        """Build the trendsummary query that names one unit-local day."""
        return {
            "unitId": unit_id,
            "period": "Hourly",
            # Names the day only; the server returns the whole local day (see get_outdoor_temperature).
            "from": f"{day.isoformat()}T12:00:00.0000000",
            "to": f"{day.isoformat()}T13:00:00.0000000",
        }

    async def get_outdoor_temperature(
        self, unit_id: str, tz: tzinfo = UTC
    ) -> Reading | None:
        """Get latest outdoor temperature for an ATA unit.

        Queries trendsummary with Hourly period, which is the only period
        whose datapoints carry genuine reading timestamps — Daily returns
        30-minute bucket aggregates whose labels are not reading times and
        whose values can diverge from the actual latest reading (issue #152's
        quality problems, plus a midnight-rollover artifact where the freshest
        Daily label leads the query time by up to an hour).

        How the request window works (ADR-031):

        1. The server returns the WHOLE unit-local day that contains "from",
           from local midnight up to now (or to the next midnight for a past
           day). It ignores "to" and the hour in "from": a request "from
           12:00" still returns a reading taken at 05:30 that morning.
        2. So "from" only names the day. It is set to local noon because noon
           is 12 hours from either midnight: the named day is the same whether
           the server reads the bound as unit-local time or as UTC. For a
           UTC-5 unit, noon read as UTC is 07:00 local, still the same date;
           midnight read as UTC would be 19:00 the previous day. This holds
           for any offset under 12 hours.
        3. The bounds carry no "Z" or offset, unlike every other report
           request (_report_params): trendsummary answers HTTP 500 to a bound
           with an offset.
        4. Yesterday is requested only when today holds no genuine reading.
           Units upload outdoor temperature only while running, so an idle
           unit's newest reading can be from the day before (#111). Either
           call failing raises, so a failure stays distinguishable from "no
           reading" (#251); the coordinator keeps the previous value on None.

        The day is chosen in the unit's own zone, and yesterday is the
        previous calendar date, never "now minus 24 hours", which names the
        wrong date the night after a 23-hour DST day.

        Args:
            unit_id: ATA unit UUID
            tz: the unit's timezone; stamps and the day are read in it

        Returns:
            A Reading (temperature in Celsius, UTC-aware datetime of the
            reading), or None if neither day holds a genuine reading
        """
        today = datetime.now(tz).date()
        for day in (today, today - timedelta(days=1)):
            params = self._trendsummary_day_params(unit_id, day)
            response = await self._api_request(
                "GET", API_REPORT_TRENDSUMMARY, params=params
            )
            if response is None:
                _LOGGER.debug(
                    "trendsummary returned None for unit %s (day=%s)", unit_id, day
                )
                continue
            reading = self._parse_outdoor_temp(response, tz, drop_final=True)
            if reading is not None:
                return reading
        return None

    async def get_atw_outdoor_temperature(
        self, unit_id: str, tz: tzinfo = UTC
    ) -> Reading | None:
        """Get latest outdoor temperature for an ATW unit.

        ATW's live /context OutdoorTemperature can be present but silently
        wrong (issue #251) or absent entirely, with no way to tell which from
        the value alone, so this always queries the comfort-graph report
        instead of ever trusting the live value.

        Uses period=Hourly with a 24h window: comfort-graph 500s for windows
        starting more than ~4 days back, so this cannot reach as far as ATA's
        48h. 24h clears the largest observed reporting gap with margin.

        Timestamps come back in the unit's own zone; pass `tz` so last_reading
        is a real age (see docs/api/atw-api-reference.md).

        Args:
            unit_id: ATW unit UUID

        Returns:
            A Reading (temperature in Celsius, UTC-aware datetime of the
            reading), or None if not available
        """
        return await self._get_report_outdoor_temperature(
            API_REPORT_COMFORT_GRAPH, unit_id, timedelta(hours=24), "comfort-graph", tz
        )

    async def get_atw_water_temperatures(
        self, unit_id: str, tz: tzinfo = UTC
    ) -> dict[str, Reading]:
        """Get every ATW water temperature in one request.

        The internaltemperatures report carries all water-temperature series for
        a unit in one response, keyed by dataset id - and those ids are exactly
        the measure names the per-measure telemetry endpoint used
        ("flow_temperature", "return_temperature", "*_zone1", "*_zone2",
        "*_boiler"), plus tank temperature and its setpoint, which /context
        already provides at 60s.

        8h lookback: the server floors "from" to midnight of its own date, in
        the unit's own timezone, and a one-day floored span is always served. 8h
        stays inside that day for any poll after 08:00 local; an earlier poll
        reaches into the previous day, which returns more data when served.
        Do not widen it: a two-day span is served at some times of day and
        refused at others (measured 2026-08-24, see
        docs/api/atw-api-reference.md). The endpoint also 500s intermittently on
        a window it serves moments later, so one failure never establishes a
        ceiling - though eight consecutive ones on a wider window did. Water temperatures
        upload sparsely, so a unit quiet for hours still has a real last reading
        worth showing, and last_reading carries its age (ADR-022) - which makes
        an old reading legible.

        Datasets for hardware the unit lacks are still present, but what they
        hold varies: an empty series on some days, a flat 25 placeholder on
        others (dated observations in docs/api/atw-api-reference.md). Neither is
        a genuine reading, and callers must still gate on capabilities - see
        telemetry_tracker.

        Args:
            unit_id: ATW unit UUID

        Returns:
            {dataset_id: Reading} for every dataset holding at least one genuine
            reading. Datasets carrying only synthetic chart points are omitted,
            so an absent key means "the endpoint answered and had nothing for
            this measure" - distinct from a raise, which means the request
            failed. Raises rather than swallowing API errors, same contract as
            the outdoor-temperature reports (issue #251).
        """
        params = self._report_params(unit_id, timedelta(hours=8))
        response = await self._api_request(
            "GET", API_REPORT_INTERNAL_TEMPERATURES, params=params
        )
        # Mobile BFF wraps the report in a list
        report = response[0] if isinstance(response, list) and response else response
        datasets = report.get("datasets", []) if isinstance(report, dict) else []
        to = report.get("to") if isinstance(report, dict) else None

        readings: dict[str, Reading] = {}
        for dataset in datasets:
            dataset_id = dataset.get("id")
            if not dataset_id:
                continue
            reading = self._latest_genuine_reading(dataset.get("data", []), tz, to)
            if reading is not None:
                readings[dataset_id] = reading
        return readings

    async def get_wifi_signal(self, unit_id: str) -> Reading | None:
        """Get a unit's newest Wi-Fi signal reading (dBm), for ATA and ATW alike.

        Three measured rules hold this together (ADR-028):

        - from/to and the response stamps are UTC. Never pass a unit timezone
          here.
        - Keep the window at one hour. The response covers about one hour from
          "from" whatever "to" is, and starts with the last reading before
          "from", so a wider window only returns older data.
        - A genuine reading can land on second 0, so the report endpoints'
          synthetic-point rule must not be applied.

        Returns:
            Reading with an int value, the newest by its own timestamp
            (ADR-022), or None when the response held no usable point
            (including a 304). A bad point costs that point only. Raises on a
            failed request, so a failure stays distinct from an empty response.
        """
        now = datetime.now(UTC)
        response = await self._api_request(
            "GET",
            API_TELEMETRY_ACTUAL.format(unit_id=unit_id),
            params={
                "from": (now - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M"),
                "to": now.strftime("%Y-%m-%d %H:%M"),
                "measure": "rssi",
            },
        )

        stamped: list[tuple[datetime, int]] = []
        for measure in (response or {}).get(API_FIELD_MEASURE_DATA) or []:
            for point in measure.get(API_FIELD_VALUES) or []:
                try:
                    stamped.append(
                        (
                            parse_api_timestamp(str(point["time"])),
                            round(float(point[API_FIELD_VALUE])),
                        )
                    )
                except (KeyError, TypeError, ValueError, OverflowError):
                    # repr escapes control characters, so a hostile value
                    # cannot forge a log line.
                    _LOGGER.debug("Skipping unparsable rssi point: %r", point)

        if not stamped:
            return None
        recorded_at, value = max(stamped)  # tuples sort by time first
        return Reading(value, recorded_at)

    def parse_energy_response(self, data: dict[str, Any] | None) -> float | None:
        """
        Parse energy telemetry response.

        Returns the most recent energy value in kWh.
        Converts from Wh (watt-hours) to kWh.

        Args:
            data: Energy telemetry response from API

        Returns:
            Energy value in kWh, or None if no data
        """
        if not data or API_FIELD_MEASURE_DATA not in data:
            return None

        measure_data = data.get(API_FIELD_MEASURE_DATA, [])
        if not measure_data:
            return None

        values = measure_data[0].get(API_FIELD_VALUES, [])
        if not values:
            return None

        # Get most recent value
        latest = values[-1]
        value_str = latest.get(API_FIELD_VALUE)
        if not value_str:
            return None

        try:
            # API returns values in Wh (watt-hours)
            # Convert to kWh for Home Assistant Energy Dashboard
            value_wh = float(value_str)
            return value_wh / 1000.0  # Convert Wh to kWh
        except (ValueError, TypeError) as err:
            _LOGGER.warning("Failed to parse energy value '%s': %s", value_str, err)
            return None
