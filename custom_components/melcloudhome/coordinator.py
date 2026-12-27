"""Data update coordinator for MELCloud Home integration."""

from __future__ import annotations

import asyncio
import contextlib
import functools
import hashlib
import inspect
import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping
from datetime import UTC, datetime, tzinfo
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.event import (
    async_track_time_interval,
    async_track_utc_time_change,
)
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api.client import MELCloudHomeClient
from .api.exceptions import ApiError, AuthenticationError, ServiceUnavailableError
from .api.models import AirToAirUnit, AirToWaterUnit, Building, UserContext
from .api.parsing import Reading
from .api.websocket import MELCloudHomeWebSocket
from .const import (
    CONF_ENABLE_WEBSOCKET,
    DEFAULT_ENABLE_WEBSOCKET,
    DOMAIN,
    MAX_TOLERATED_POLL_FAILURES,
    UPDATE_INTERVAL,
    UPDATE_INTERVAL_OUTDOOR_TEMP,
    UPDATE_INTERVAL_TELEMETRY,
    UPDATE_INTERVAL_WIFI_SIGNAL,
)
from .control_client_ata import ATAControlClient
from .control_client_atw import ATWControlClient
from .energy_tracker_ata import ATAEnergyTracker
from .energy_tracker_atw import ATWEnergyTracker
from .energy_tracker_base import account_storage_suffix
from .helpers import resolve_unit_timezone
from .telemetry_tracker import TelemetryTracker
from .wifi_signal_tracker import WifiSignalTracker

if TYPE_CHECKING:
    from homeassistant.helpers.event import CALLBACK_TYPE

_LOGGER = logging.getLogger(__name__)

# UpdateFailed grew retry_after in HA 2025.12 (core #153550); the hacs.json
# floor is 2025.8, so older cores get a plain UpdateFailed and retry at the
# coordinator's regular cadence instead of our escalating outage backoff.
_UPDATE_FAILED_HAS_RETRY_AFTER = (
    "retry_after" in inspect.signature(UpdateFailed.__init__).parameters
)


def energy_poll_slot(entry_id: str) -> tuple[int, int]:
    """Minute (20-27) and second of an install's half-hourly energy poll.

    Polls run at :MM:SS and 30 minutes later, late in each half hour so that
    little of an hour's energy is published after the hour ends: HA's Energy
    dashboard books a rise into the hour it is seen, not the hour it was used.
    The spread, stable per config entry, keeps every install from polling
    MELCloud in the same second (ADR-027).
    """
    h = int(hashlib.sha256(entry_id.encode()).hexdigest(), 16)
    return 20 + h % 8, h // 8 % 60


class MELCloudHomeCoordinator(DataUpdateCoordinator[UserContext]):
    """Class to manage fetching MELCloud Home data."""

    def __init__(
        self,
        hass: HomeAssistant,
        client: MELCloudHomeClient,
        email: str,
        password: str,
        config_entry: Any = None,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
        )
        self.client = client
        self._email = email
        self._password = password
        self._config_entry = config_entry
        # Caches for O(1) lookups
        self._unit_to_building: dict[str, Building] = {}
        self._units: dict[str, AirToAirUnit] = {}
        # ATW unit caches (same pattern as ATA)
        self._atw_unit_to_building: dict[str, Building] = {}
        self._atw_units: dict[str, AirToWaterUnit] = {}
        # Energy tracking cancellation callback
        self._cancel_energy_updates: CALLBACK_TYPE | None = None
        # SPIKE: Telemetry tracking cancellation callback
        self._cancel_telemetry_updates: CALLBACK_TYPE | None = None
        self._cancel_wifi_signal_updates: CALLBACK_TYPE | None = None
        # First energy/telemetry fetch runs off the setup path (ADR-021)
        self._startup_fetch_task: asyncio.Task[None] | None = None
        # Real-time WebSocket listener (default-on accelerator — issue #174)
        self._websocket: MELCloudHomeWebSocket | None = None
        self._ws_task: asyncio.Task[None] | None = None
        self.ws_last_delta_at: datetime | None = None
        # Re-authentication lock to prevent concurrent re-auth attempts
        self._reauth_lock = asyncio.Lock()

        # Energy storage is scoped per account so two config entries never
        # share a file (issue #290)
        account_suffix = account_storage_suffix(config_entry)

        # Initialize ATA energy tracker
        self.energy_tracker = ATAEnergyTracker(
            hass=hass,
            client=client,
            execute_with_retry=self._execute_with_retry,
            get_coordinator_data=lambda: self.data,
            account_suffix=account_suffix,
        )

        # Initialize ATW energy tracker
        self.energy_tracker_atw = ATWEnergyTracker(
            hass=hass,
            client=client.atw,  # Pass ATW-specific client, not facade
            execute_with_retry=self._execute_with_retry,
            get_coordinator_data=lambda: self.data,
            account_suffix=account_suffix,
        )

        # Initialize telemetry tracker
        self.telemetry_tracker = TelemetryTracker(
            hass=hass,
            client=client,
            execute_with_retry=self._execute_with_retry,
            get_coordinator_data=lambda: self.data,
        )

        # Wi-Fi signal for both device types from the telemetry rssi series
        # (ADR-028). It reads the caches, which _rebuild_caches refills on
        # every poll, so it always applies to the current unit objects.
        self.wifi_signal_tracker = WifiSignalTracker(
            client=client,
            execute_with_retry=self._execute_with_retry,
            get_units=lambda: [*self._units.values(), *self._atw_units.values()],
        )

        # Persist tokens when client refreshes proactively
        client.set_on_tokens_refreshed(self._persist_tokens)

        # Outage backoff: tracks consecutive 5xx failures for retry spacing
        self._outage_retry_count: int = 0
        self._transient_poll_failures: int = 0

        # Outdoor temperature tracking for ATA devices
        self._last_outdoor_temp_poll: dict[
            str, datetime
        ] = {}  # Per-unit last poll time

        # Units in an outdoor-temp failure streak. Warn on entry, stay quiet
        # inside, re-arm on the next success.
        self._outdoor_temp_failing: set[str] = set()

        # Initialize ATA control client
        self.control_client_ata = ATAControlClient(
            hass=hass,
            client=client,
            execute_with_retry=self._execute_with_retry,
            get_device=self.get_ata_device,
            async_request_refresh=self.async_request_refresh,
            async_update_listeners=self.async_update_listeners,
        )

        # Initialize ATW control client
        self.control_client_atw = ATWControlClient(
            hass=hass,
            client=client,
            execute_with_retry=self._execute_with_retry,
            get_atw_device=self.get_atw_device,
            async_request_refresh=self.async_request_refresh,
            async_update_listeners=self.async_update_listeners,
        )

    def _persist_tokens(self) -> None:
        """Persist current token state to config entry."""
        if self._config_entry is None:
            return
        self.hass.config_entries.async_update_entry(
            self._config_entry,
            data={**self._config_entry.data, **self.client.get_token_snapshot()},
        )

    def _tolerate_poll_failure(self, err: BaseException) -> UserContext | None:
        """Return the previous data if this failed poll should be ridden out.

        One timed-out, dropped or 5xx poll used to mark every entity
        unavailable until the next poll succeeded 60 s later (#309). The
        first MAX_TOLERATED_POLL_FAILURES consecutive failures keep the last
        data; the one after is a real outage and the caller propagates it.
        None means "do not tolerate": no data held yet, or budget spent.
        """
        previous: UserContext | None = self.data
        if (
            previous is None
            or self._transient_poll_failures >= MAX_TOLERATED_POLL_FAILURES
        ):
            return None
        self._transient_poll_failures += 1
        _LOGGER.warning(
            "MELCloud poll failed (%s); keeping the last data until the next poll"
            " (%d of %d tolerated)",
            str(err) or type(err).__name__,
            self._transient_poll_failures,
            MAX_TOLERATED_POLL_FAILURES,
        )
        return previous

    async def _async_update_data(self) -> UserContext:
        """Fetch data from API endpoint."""
        try:
            # Auth handled transparently by _api_request (proactive refresh)
            # and _execute_with_retry (401 recovery with refresh → login fallback)
            context: UserContext = await self._execute_with_retry(
                self.client.get_user_context,
                "coordinator_update",
            )
        except ServiceUnavailableError as err:
            if (previous := self._tolerate_poll_failure(err)) is not None:
                return previous
            self._outage_retry_count += 1
            retry_after = min(120 * 2 ** (self._outage_retry_count - 1), 900)
            _LOGGER.warning(
                "MELCloud service unavailable, retrying in %ds", retry_after
            )
            if _UPDATE_FAILED_HAS_RETRY_AFTER:
                raise UpdateFailed(str(err), retry_after=retry_after) from err
            raise UpdateFailed(str(err)) from err
        except ConfigEntryAuthFailed:
            raise
        except (TimeoutError, HomeAssistantError) as err:
            if (previous := self._tolerate_poll_failure(err)) is not None:
                return previous
            raise

        self._outage_retry_count = 0
        if self._transient_poll_failures:
            _LOGGER.info(
                "MELCloud poll recovered after %d failed poll(s)",
                self._transient_poll_failures,
            )
            self._transient_poll_failures = 0

        # Debug logging: Log verbose device states (controlled by HA logger config)
        for building in context.buildings:
            # Log ATA (Air-to-Air) devices
            for ata_unit in building.air_to_air_units:
                _LOGGER.debug(
                    "ATA Poll: %s | Power=%s | Mode=%s | Temp: %s°C→%s°C | Fan=%s",
                    ata_unit.name,
                    ata_unit.power,
                    ata_unit.operation_mode,
                    ata_unit.room_temperature,
                    ata_unit.set_temperature,
                    ata_unit.set_fan_speed,
                )

            # Log ATW (Air-to-Water) devices
            for atw_unit in building.air_to_water_units:
                # Build log message with Zone 2 if device has it
                base_msg = "ATW Poll: %s | Power=%s | Standby=%s | OpStatus=%s | OpModeZ1=%s | ForcedDHW=%s | Z1: %s°C→%s°C"
                base_args = [
                    atw_unit.name,
                    atw_unit.power,
                    atw_unit.in_standby_mode,
                    atw_unit.operation_status,
                    atw_unit.operation_mode_zone1,
                    atw_unit.forced_hot_water_mode,
                    atw_unit.room_temperature_zone1,
                    atw_unit.set_temperature_zone1,
                ]

                if atw_unit.capabilities.has_zone2:
                    base_msg += " | Z2: %s°C→%s°C"
                    base_args.extend(
                        [
                            atw_unit.room_temperature_zone2,
                            atw_unit.set_temperature_zone2,
                        ]
                    )

                base_msg += " | DHW: %s°C→%s°C"
                base_args.extend(
                    [
                        atw_unit.tank_water_temperature,
                        atw_unit.set_tank_water_temperature,
                    ]
                )

                _LOGGER.debug(base_msg, *base_args)

        # Update outdoor temperature for ATA devices (30 minute interval).
        # Runs for both known-sensor and no-sensor units so idle-at-startup
        # units recover automatically when the AC next runs.
        await self._poll_outdoor_temperature(
            (
                unit
                for building in context.buildings
                for unit in building.air_to_air_units
            ),
            self._units,
            self.client.get_outdoor_temperature,
            "outdoor temperature",
        )

        # Update outdoor temperature for ATW devices via comfort-graph.
        # Live /context OutdoorTemperature can be silently wrong (issue #251)
        # or absent, with no way to tell which from the value alone, so this
        # never trusts it - comfort-graph is the sole source, same as ATA's
        # trendsummary-only value above. Shares _last_outdoor_temp_poll with
        # ATA - unit IDs are unique across device types.
        await self._poll_outdoor_temperature(
            (
                atw_unit
                for building in context.buildings
                for atw_unit in building.air_to_water_units
            ),
            self._atw_units,
            self.client.get_atw_outdoor_temperature,
            "ATW outdoor temperature",
        )

        # A lapsing share removes a unit mid-streak; without this it never
        # warns again when it returns still failing.
        live_unit_ids: set[str] = set()
        for building in context.buildings:
            live_unit_ids.update(unit.id for unit in building.air_to_air_units)
            live_unit_ids.update(unit.id for unit in building.air_to_water_units)
        self._outdoor_temp_failing &= live_unit_ids

        # Update caches for O(1) lookups
        self._rebuild_caches(context)
        return context

    async def async_get_unit_inventory(self) -> set[str]:
        """Get a fresh inventory, without the normal poll's cached-data fallback."""
        unit_ids: set[str] = await self._execute_with_retry(
            self.client.get_unit_inventory, "device_removal_inventory"
        )
        return unit_ids

    def _rebuild_caches(self, context: UserContext) -> None:
        """Rebuild lookup caches from context data."""
        self._unit_to_building.clear()
        self._units.clear()
        self._atw_unit_to_building.clear()
        self._atw_units.clear()

        for building in context.buildings:
            # Cache A2A units (existing)
            for unit in building.air_to_air_units:
                self._units[unit.id] = unit
                self._unit_to_building[unit.id] = building

            # Cache A2W units
            for atw_unit in building.air_to_water_units:
                self._atw_units[atw_unit.id] = atw_unit
                self._atw_unit_to_building[atw_unit.id] = building

        # Update energy data for ATA units using energy tracker
        self.energy_tracker.update_unit_energy_data(self._units)

        # Update energy data for ATW units using ATW energy tracker
        self.energy_tracker_atw.update_unit_energy_data(self._atw_units)

        # Update telemetry data for ATW units using telemetry tracker
        self.telemetry_tracker.update_unit_telemetry_data(self._atw_units)

        # Re-apply the Wi-Fi signal onto the new unit objects
        self.wifi_signal_tracker.apply()

    async def _update_single_energy_tracker(
        self,
        tracker: Any,
        units_dict: dict[str, Any],
        now: Any = None,
    ) -> None:
        """Update a single energy tracker and its units.

        Args:
            tracker: Energy tracker instance (energy_tracker or energy_tracker_atw)
            units_dict: Dictionary of units to update (self._units or self._atw_units)
            now: Optional timestamp for scheduled updates
        """
        await tracker.async_update_energy_data(now)
        tracker.update_unit_energy_data(units_dict)

    async def _fetch_and_update_tracker(
        self,
        tracker_name: str,
        fetch_method: Callable[[], Awaitable[None]],
        update_method: Callable[[dict[str, Any]], None],
        units_dict: dict[str, Any],
    ) -> None:
        """Fetch and update a tracker (energy or telemetry).

        Args:
            tracker_name: Human-readable tracker name for logging (e.g., "ATA energy")
            fetch_method: Async method to fetch data (e.g., tracker.async_update_energy_data)
            update_method: Method to update units (e.g., tracker.update_unit_energy_data)
            units_dict: Dictionary of units to update (self._units or self._atw_units)
        """
        try:
            await fetch_method()
            _LOGGER.info("Initial %s fetch completed", tracker_name)
            update_method(units_dict)
        except Exception as err:
            _LOGGER.exception("Error during initial %s fetch: %s", tracker_name, err)

    async def async_setup(self) -> None:
        """Set up the coordinator with energy polling."""
        _LOGGER.info("Setting up energy polling for MELCloud Home")

        # Set up both energy trackers
        await self.energy_tracker.async_setup()
        await self.energy_tracker_atw.async_setup()

        # Schedule energy updates at this install's half-hourly slots
        async def _update_energy_with_listeners(now):
            """Update energy and notify listeners."""
            # Update both trackers in parallel for efficiency
            await asyncio.gather(
                self._update_single_energy_tracker(
                    self.energy_tracker, self._units, now
                ),
                self._update_single_energy_tracker(
                    self.energy_tracker_atw, self._atw_units, now
                ),
                return_exceptions=True,
            )
            self.async_update_listeners()

        minute, second = energy_poll_slot(self._config_entry.entry_id)
        self._cancel_energy_updates = async_track_utc_time_change(
            self.hass,
            _update_energy_with_listeners,
            minute=(minute, minute + 30),
            second=second,
        )
        _LOGGER.info(
            "Energy polling scheduled at :%02d:%02d and :%02d:%02d past each hour",
            minute,
            second,
            minute + 30,
            second,
        )

        # Setup telemetry tracker
        await self.telemetry_tracker.async_setup()

        # Schedule periodic telemetry updates (60 minutes)
        async def _update_telemetry_with_listeners(now):
            """Update telemetry and notify listeners."""
            await self.telemetry_tracker.async_update_telemetry_data(now)
            self.telemetry_tracker.update_unit_telemetry_data(self._atw_units)
            self.async_update_listeners()

        self._cancel_telemetry_updates = async_track_time_interval(
            self.hass,
            _update_telemetry_with_listeners,
            UPDATE_INTERVAL_TELEMETRY,
        )
        _LOGGER.info("Telemetry polling scheduled (every 60 minutes)")

        # Wi-Fi signal: one request per unit every 30 minutes (ADR-028).
        # Restart-anchored like telemetry; ADR-021 found that spreads installs.
        async def _update_wifi_signal_with_listeners(now):
            """Update Wi-Fi signal and notify listeners."""
            await self.wifi_signal_tracker.async_update()
            self.async_update_listeners()

        self._cancel_wifi_signal_updates = async_track_time_interval(
            self.hass,
            _update_wifi_signal_with_listeners,
            UPDATE_INTERVAL_WIFI_SIGNAL,
        )
        _LOGGER.info("Wi-Fi signal polling scheduled (every 30 minutes)")

        # Deferred off the setup path — see _run_startup_fetch (ADR-021).
        self._startup_fetch_task = self._config_entry.async_create_background_task(
            self.hass, self._run_startup_fetch(), name=f"{DOMAIN}-startup-fetch"
        )

        # Start the real-time WebSocket listener unless opted out
        self._async_setup_websocket()

    async def _run_startup_fetch(self) -> None:
        """Run the first energy, telemetry and Wi-Fi signal fetch off the setup path.

        Deferred out of async_setup (ADR-021) so ~22 sequential paced
        requests don't block entity creation on every restart. The periodic
        timers are registered eagerly in async_setup, so if this is
        cancelled or fails, polling still recovers at the next tick.
        """
        await asyncio.gather(
            self._fetch_and_update_tracker(
                "ATA energy",
                self.energy_tracker.async_update_energy_data,
                self.energy_tracker.update_unit_energy_data,
                self._units,
            ),
            self._fetch_and_update_tracker(
                "ATW energy",
                self.energy_tracker_atw.async_update_energy_data,
                self.energy_tracker_atw.update_unit_energy_data,
                self._atw_units,
            ),
            return_exceptions=True,
        )
        await self._fetch_and_update_tracker(
            "telemetry",
            self.telemetry_tracker.async_update_telemetry_data,
            self.telemetry_tracker.update_unit_telemetry_data,
            self._atw_units,
        )
        # Last: the least important fetch here, and it never raises (a unit's
        # failure costs that unit only).
        await self.wifi_signal_tracker.async_update()
        _LOGGER.info("Initial Wi-Fi signal fetch completed")
        # One notification once everything has settled, rather than two
        # progressive refreshes the user can't act on differently.
        self.async_update_listeners()

    def _websocket_enabled(self) -> bool:
        """Whether the WebSocket accelerator should run (default on)."""
        if self._config_entry is None:
            return False
        return bool(
            self._config_entry.options.get(
                CONF_ENABLE_WEBSOCKET, DEFAULT_ENABLE_WEBSOCKET
            )
        )

    def _async_setup_websocket(self) -> None:
        """Launch the WebSocket listener as a background task if enabled."""
        if not self._websocket_enabled() or self._config_entry is None:
            return

        self._websocket = MELCloudHomeWebSocket(
            self.client,
            on_delta=self._on_ws_delta,
            on_state_change=self._on_ws_state_change,
        )
        # Entry-scoped: HA cancels the task on entry unload/reload, so
        # shutdown needs no manual cancel bookkeeping.
        self._ws_task = self._config_entry.async_create_background_task(
            self.hass, self._websocket.run(), name=f"{DOMAIN}-websocket"
        )
        _LOGGER.info("Real-time WebSocket listener started")

    async def _on_ws_delta(self, unit_id: str, changed: list[str]) -> None:
        """Handle a pushed per-unit state change by refreshing (debounced)."""
        _LOGGER.debug("WebSocket delta for %s: %s", unit_id, changed)
        self.ws_last_delta_at = datetime.now(UTC)
        await self.async_request_refresh_debounced()

    def _on_ws_state_change(self, connected: bool) -> None:
        """Push the new WebSocket connection state to entities."""
        self.async_update_listeners()

    @property
    def ws_enabled(self) -> bool:
        """Whether the WebSocket accelerator is enabled for this entry."""
        return self._websocket_enabled()

    @property
    def ws_connected(self) -> bool:
        """Whether the WebSocket is currently connected."""
        return self._websocket is not None and self._websocket.connected

    def ws_diagnostics(self) -> dict[str, Any]:
        """WebSocket state for the diagnostics dump (no credentials)."""
        return {
            "enabled": self.ws_enabled,
            "connected": self.ws_connected,
            "last_delta_at": self.ws_last_delta_at.isoformat()
            if self.ws_last_delta_at
            else None,
            "reconnect_count": self._websocket.reconnect_count
            if self._websocket
            else 0,
            "current_backoff": self._websocket.current_backoff
            if self._websocket
            else None,
        }

    def get_unit_energy(self, unit_id: str) -> float | None:
        """Get cached energy data for a unit (in kWh).

        Args:
            unit_id: Unit ID to query

        Returns:
            Cumulative energy in kWh, or None if not available
        """
        return self.energy_tracker.get_unit_energy(unit_id)

    async def async_shutdown(self) -> None:
        """Shutdown the coordinator."""
        await super().async_shutdown()
        self.control_client_ata.cancel_pending_refresh()
        self.control_client_atw.cancel_pending_refresh()
        if self._cancel_energy_updates:
            self._cancel_energy_updates()
        if self._cancel_telemetry_updates:
            self._cancel_telemetry_updates()
        if self._cancel_wifi_signal_updates:
            self._cancel_wifi_signal_updates()
        if self._websocket is not None:
            # The entry-scoped background task is cancelled by HA on entry
            # unload; stop() just makes the run loop exit cleanly if the
            # socket errors out first (e.g. when the client closes below).
            self._websocket.stop()
            self._ws_task = None
        if self._startup_fetch_task is not None and not self._startup_fetch_task.done():
            self._startup_fetch_task.cancel()
            # Logged because suppressing CancelledError below is otherwise
            # silent: without this, a reload mid-fetch leaves a truncated
            # "Initial ... fetch completed" sequence with no stated reason.
            _LOGGER.debug("Startup fetch cancelled before completion (entry unload)")
            # Awaited, not just cancelled: HA's own background-task cleanup
            # runs after async_unload_entry has closed the client (ADR-021).
            with contextlib.suppress(asyncio.CancelledError):
                await self._startup_fetch_task
        await self.client.close()

    def get_ata_device(self, unit_id: str) -> AirToAirUnit | None:
        """Get ATA device by ID - O(1) lookup."""
        return self._units.get(unit_id)

    def get_building_for_ata_device(self, unit_id: str) -> Building | None:
        """Get the building that contains the specified ATA device - O(1) lookup."""
        return self._unit_to_building.get(unit_id)

    def get_atw_device(self, unit_id: str) -> AirToWaterUnit | None:
        """Get ATW device by ID from cache.

        Args:
            unit_id: ATW device unit ID

        Returns:
            Cached AirToWaterUnit device if found, None otherwise
        """
        return self._atw_units.get(unit_id)

    def get_building_for_atw_device(self, unit_id: str) -> Building | None:
        """Get the building that contains the specified ATW device - O(1) lookup.

        Args:
            unit_id: ATW device unit ID

        Returns:
            Building containing the device, or None if not found
        """
        return self._atw_unit_to_building.get(unit_id)

    async def _execute_with_retry(
        self,
        operation: Callable[[], Awaitable[Any]],
        operation_name: str = "API operation",
    ) -> Any:
        """
        Execute operation with automatic re-auth on session expiry.

        Uses double-check pattern to prevent concurrent re-auth attempts:
        1. Try operation
        2. If 401, acquire lock
        3. Try again (double-check - another task may have fixed it)
        4. If still 401, re-authenticate
        5. Retry after successful re-auth

        Args:
            operation: Async callable to execute (no arguments)
            operation_name: Human-readable name for logging

        Returns:
            Result of operation

        Raises:
            ConfigEntryAuthFailed: If re-authentication fails (triggers HA repair UI)
            HomeAssistantError: For other API errors

        Note: This changes behavior from UpdateFailed to ConfigEntryAuthFailed,
        which immediately shows repair UI instead of retrying with backoff.
        """
        try:
            # First attempt
            return await operation()

        except AuthenticationError:
            # Session expired - use lock to prevent concurrent re-auth
            async with self._reauth_lock:
                # Double-check: another task may have already re-authenticated
                try:
                    _LOGGER.debug(
                        "%s failed with session expired, retrying after lock",
                        operation_name,
                    )
                    return await operation()
                except AuthenticationError:
                    pass

                # Try token refresh first (cheaper than full re-login)
                if self.client.has_refresh_token:
                    try:
                        await self.client.refresh_access_token()
                        self._persist_tokens()
                        return await operation()
                    except AuthenticationError:
                        _LOGGER.debug(
                            "Token refresh failed, falling back to full re-login"
                        )

                # Full re-login
                _LOGGER.debug("Re-authenticating with full login")
                try:
                    await self.client.login(self._email, self._password)
                    self._persist_tokens()
                except AuthenticationError as err:
                    raise ConfigEntryAuthFailed(
                        "Re-authentication failed. Please reconfigure the integration."
                    ) from err

            # Retry operation after successful re-auth (outside lock)
            try:
                return await operation()
            except AuthenticationError as err:
                raise ConfigEntryAuthFailed(
                    "Authentication failed after re-auth. Please reconfigure."
                ) from err

        except ServiceUnavailableError:
            # Don't retry or re-auth on server outage — let it propagate
            # so _async_update_data can raise UpdateFailed for backoff
            _LOGGER.warning(
                "MELCloud service unavailable during %s, backing off",
                operation_name,
            )
            raise

        except ApiError as err:
            _LOGGER.error("API error during %s: %s", operation_name, err)
            raise HomeAssistantError(f"API error: {err}") from err

    async def _poll_outdoor_temperature(
        self,
        units: Iterable[AirToAirUnit | AirToWaterUnit],
        cache: Mapping[str, AirToAirUnit | AirToWaterUnit],
        get_temp: Callable[[str, tzinfo], Awaitable[Reading | None]],
        log_label: str,
    ) -> None:
        """Poll outdoor temperature for a set of units, shared by ATA and ATW.

        Preserves the previous value across updates, polls only when
        _should_poll_outdoor_temp allows it, and never resets to None on
        failure - a failed poll just leaves whatever value (or None) was
        already there until the next successful one.
        """
        for unit in units:
            unit_id = unit.id

            if unit_id in cache:
                old_unit = cache[unit_id]
                unit.has_outdoor_temp_sensor = old_unit.has_outdoor_temp_sensor
                unit.outdoor_temp_reading = old_unit.outdoor_temp_reading
                unit.outdoor_temp_last_error = old_unit.outdoor_temp_last_error
                unit.outdoor_temp_last_error_at = old_unit.outdoor_temp_last_error_at
                unit.outdoor_temp_last_poll_at = old_unit.outdoor_temp_last_poll_at

            if not self._should_poll_outdoor_temp(unit_id):
                continue

            try:
                tz = await resolve_unit_timezone(self.hass, unit.time_zone)
                reading = await self._execute_with_retry(
                    functools.partial(get_temp, unit_id, tz), log_label
                )
                self._record_outdoor_temp_poll(unit_id)
                unit.outdoor_temp_last_error = None
                unit.outdoor_temp_last_error_at = None
                unit.outdoor_temp_last_poll_at = datetime.now(UTC)

                if unit_id in self._outdoor_temp_failing:
                    self._outdoor_temp_failing.discard(unit_id)
                    # Warning, not info: at WARNING the failure would
                    # otherwise read as never closing.
                    _LOGGER.warning("%s for %s is working again", log_label, unit.name)

                if reading is not None:
                    unit.has_outdoor_temp_sensor = True
                    unit.outdoor_temp_reading = reading
                    _LOGGER.debug(
                        "%s for %s: %.1f°C (recorded %s)",
                        log_label,
                        unit.name,
                        reading.value,
                        reading.recorded_at,
                    )
                else:
                    _LOGGER.debug("No %s data for %s", log_label, unit.name)
            except Exception as err:
                failed_at = datetime.now(UTC)
                self._record_outdoor_temp_poll(unit_id)
                unit.outdoor_temp_last_error = f"{type(err).__name__}: {err}"
                unit.outdoor_temp_last_error_at = failed_at
                unit.outdoor_temp_last_poll_at = failed_at
                _LOGGER.debug(
                    "Failed to fetch %s for %s",
                    log_label,
                    unit.name,
                    exc_info=True,
                )
                if unit_id not in self._outdoor_temp_failing:
                    self._outdoor_temp_failing.add(unit_id)
                    _LOGGER.warning(
                        "%s for %s failed and the sensor will keep its previous "
                        "value until a poll succeeds: %s",
                        log_label,
                        unit.name,
                        err,
                    )

    def _should_poll_outdoor_temp(self, unit_id: str) -> bool:
        """Check if outdoor temp should be polled for a specific unit."""
        last_poll = self._last_outdoor_temp_poll.get(unit_id)
        if last_poll is None:
            return True
        return datetime.now(UTC) - last_poll > UPDATE_INTERVAL_OUTDOOR_TEMP

    def _record_outdoor_temp_poll(self, unit_id: str) -> None:
        """Record that outdoor temp was polled for a unit."""
        self._last_outdoor_temp_poll[unit_id] = datetime.now(UTC)

    def reset_outdoor_temp_polling(self) -> None:
        """Clear outdoor temp poll history so the next refresh re-polls all units.

        Public so tests can simulate the polling interval elapsing without
        reaching into a private attribute.
        """
        self._last_outdoor_temp_poll.clear()

    # =================================================================
    # Air-to-Air (A2A) Control Methods - Delegate to ATAControlClient
    # =================================================================

    async def async_set_power_and_mode(
        self, unit_id: str, power: bool, mode: str, fan_speed: str | None = None
    ) -> None:
        """Set power, operation mode and optionally fan speed in one call."""
        return await self.control_client_ata.async_set_power_and_mode(
            unit_id, power, mode, fan_speed
        )

    async def async_set_power(
        self, unit_id: str, power: bool, fan_speed: str | None = None
    ) -> None:
        """Set power state, and optionally a fan speed, in one call."""
        return await self.control_client_ata.async_set_power(unit_id, power, fan_speed)

    async def async_set_temperature(self, unit_id: str, temperature: float) -> None:
        """Set target temperature with automatic session recovery."""
        return await self.control_client_ata.async_set_temperature(unit_id, temperature)

    async def async_set_fan_speed(self, unit_id: str, fan_speed: str) -> None:
        """Set fan speed with automatic session recovery."""
        return await self.control_client_ata.async_set_fan_speed(unit_id, fan_speed)

    async def async_set_vane_vertical(self, unit_id: str, vertical: str) -> None:
        """Set vertical vane position (horizontal axis untouched)."""
        return await self.control_client_ata.async_set_vane_vertical(unit_id, vertical)

    async def async_set_vane_horizontal(self, unit_id: str, horizontal: str) -> None:
        """Set horizontal vane position (vertical axis untouched)."""
        return await self.control_client_ata.async_set_vane_horizontal(
            unit_id, horizontal
        )

    # =================================================================
    # Air-to-Water (A2W) Heat Pump Control Methods - Delegate to ATWControlClient
    # =================================================================

    async def async_set_power_atw(self, unit_id: str, power: bool) -> None:
        """Set ATW heat pump power with automatic session recovery."""
        return await self.control_client_atw.async_set_power(unit_id, power)

    async def async_set_temperature_zone1(
        self, unit_id: str, temperature: float
    ) -> None:
        """Set Zone 1 target temperature."""
        return await self.control_client_atw.async_set_temperature_zone1(
            unit_id, temperature
        )

    async def async_set_temperature_zone2(
        self, unit_id: str, temperature: float
    ) -> None:
        """Set Zone 2 target temperature."""
        return await self.control_client_atw.async_set_temperature_zone2(
            unit_id, temperature
        )

    async def async_set_mode_zone1(self, unit_id: str, mode: str) -> None:
        """Set Zone 1 heating strategy."""
        return await self.control_client_atw.async_set_mode_zone1(unit_id, mode)

    async def async_set_mode_zone2(self, unit_id: str, mode: str) -> None:
        """Set Zone 2 heating strategy."""
        return await self.control_client_atw.async_set_mode_zone2(unit_id, mode)

    async def async_set_dhw_temperature(self, unit_id: str, temperature: float) -> None:
        """Set DHW tank target temperature."""
        return await self.control_client_atw.async_set_dhw_temperature(
            unit_id, temperature
        )

    async def async_set_forced_hot_water(self, unit_id: str, enabled: bool) -> None:
        """Enable/disable forced DHW priority mode."""
        return await self.control_client_atw.async_set_forced_hot_water(
            unit_id, enabled
        )

    async def async_request_refresh_debounced(self, delay: float = 2.0) -> None:
        """Request a coordinator refresh with debouncing."""
        return await self.control_client_ata.async_request_refresh_debounced(delay)
