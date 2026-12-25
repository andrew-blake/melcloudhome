"""Fixtures for Home Assistant integration tests.

These fixtures require pytest-homeassistant (latest HA) or
pytest-homeassistant-custom-component (floor). Both register their plugin
through an entry point; see ha_testing.py.
"""

import asyncio
import json
import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock, PropertyMock, patch

import aiohttp
import pytest

from custom_components.melcloudhome.api.parsing import Reading

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from custom_components.melcloudhome.api.models import Building, UserContext
    from custom_components.melcloudhome.api.models_ata import (
        AirToAirCapabilities,
        AirToAirUnit,
        ProtectionModeState,
    )
    from custom_components.melcloudhome.api.models_atw import AirToWaterUnit

    from .ha_testing import MockConfigEntry


# Deprecation guard: fail the run if Home Assistant logs a deprecation for this
# integration (#400 would have been caught). Collected for the whole session,
# because HA logs some deprecations once per process, at class definition, in
# whichever test first imports the platform.
_DEPRECATION_ALLOWLIST = (
    # config_flow.py gates "Connect to Mock Server" on show_advanced_options.
    # Tracked in _claude/BACKLOG.md ("`show_advanced_options` deprecated,
    # removed in HA 2027.6"). Delete this entry when that fix lands.
    "The deprecated function show_advanced_options was called from melcloudhome.",
)


class _DeprecationCollector(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.found: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        message = record.getMessage()
        if "melcloudhome" not in message and "melcloudhome" not in record.name:
            return
        if "deprecat" not in message.lower() and (
            "stop working in Home Assistant" not in message
        ):
            return
        if not message.startswith(_DEPRECATION_ALLOWLIST):
            self.found.append(f"{record.name}: {message}")


_deprecations = _DeprecationCollector()


def pytest_configure(config: pytest.Config) -> None:
    logging.getLogger().addHandler(_deprecations)


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    problems = list(dict.fromkeys(_deprecations.found))
    # Self-check: if anything detached the handler, the run went unguarded.
    if _deprecations not in logging.getLogger().handlers:
        problems.append("the guard's handler is no longer on the root logger")
    if not problems:
        return
    session.exitstatus = pytest.ExitCode.TESTS_FAILED
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    if reporter is not None:
        reporter.section("Deprecation guard (melcloudhome)")
        for line in problems:
            reporter.line(line)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Enable custom integrations in all tests."""
    yield


@pytest.fixture(autouse=True)
def pin_test_language(hass):
    """Pin HA's language so translated entity names are deterministic.

    An entity's name comes from its translation_key (#240/#246), and new
    entity IDs are built from it; test_entity_naming.py asserts those names.
    Without this pin they would depend on the HA test package's undeclared
    default language.
    """
    hass.config.language = "en"
    yield


# Mock path for MELCloudHomeClient in config_flow
MOCK_CLIENT_CONFIG_FLOW = (
    "custom_components.melcloudhome.config_flow.MELCloudHomeClient"
)


@pytest.fixture
def mock_melcloud_client():
    """Mock MELCloudHomeClient for config_flow tests."""
    with patch(MOCK_CLIENT_CONFIG_FLOW) as mock_client:
        client = mock_client.return_value
        client.login = AsyncMock()
        client.close = AsyncMock()
        yield client


@pytest.fixture
def mock_setup_entry():
    """Mock async_setup_entry to skip actual setup during config flow tests."""
    from custom_components.melcloudhome.const import DOMAIN

    with patch(
        f"custom_components.{DOMAIN}.async_setup_entry",
        return_value=True,
    ) as mock_setup:
        yield mock_setup


# Mock path for MELCloudHomeClient in main integration
MOCK_CLIENT_PATH = "custom_components.melcloudhome.MELCloudHomeClient"

TEST_ATW_UNIT_ID = "0efc1234-5678-9abc-def0-123456789abc"
TEST_ATW_BUILDING_ID = "building-test-id"

EntityKey = tuple[str, str]  # (domain, unique_id)


def entity_id_for(hass: "HomeAssistant", key: EntityKey) -> str:
    """Look up an entity's ID in the entity registry by its unique_id.

    Tests never hard-code entity IDs: from HA 2026.6 a generated ID carries
    the device's area, and the post-setup dialog can rewrite it (#403).
    """
    found = find_entity_id(hass, key)
    assert found is not None, f"no {key[0]} entity with unique_id {key[1]!r}"
    return found


def find_entity_id(hass: "HomeAssistant", key: EntityKey) -> str | None:
    """Entity ID for (domain, unique_id), or None if it was never created."""
    from homeassistant.helpers import entity_registry as er

    from custom_components.melcloudhome.const import DOMAIN

    found: str | None = er.async_get(hass).async_get_entity_id(key[0], DOMAIN, key[1])
    return found


# Test entity keys for TEST_ATW_UNIT_ID
TEST_CLIMATE_ZONE1_ENTITY_ID = ("climate", f"{TEST_ATW_UNIT_ID}_zone_1")
TEST_WATER_HEATER_ENTITY_ID = ("water_heater", f"{TEST_ATW_UNIT_ID}_tank")
TEST_SWITCH_SYSTEM_POWER = ("switch", f"{TEST_ATW_UNIT_ID}_system_power")
TEST_SENSOR_ZONE1_TEMP = ("sensor", f"{TEST_ATW_UNIT_ID}_zone_1_temperature")
TEST_SENSOR_TANK_TEMP = ("sensor", f"{TEST_ATW_UNIT_ID}_tank_temperature")
TEST_SENSOR_ENERGY_CONSUMED = ("sensor", f"{TEST_ATW_UNIT_ID}_energy_consumed")
TEST_SENSOR_ENERGY_PRODUCED = ("sensor", f"{TEST_ATW_UNIT_ID}_energy_produced")
TEST_SENSOR_COP = ("sensor", f"{TEST_ATW_UNIT_ID}_cop")
TEST_BINARY_SENSOR_ERROR = ("binary_sensor", f"{TEST_ATW_UNIT_ID}_error_state")
TEST_BINARY_SENSOR_CONNECTION = (
    "binary_sensor",
    f"{TEST_ATW_UNIT_ID}_connection_state",
)
TEST_CLIMATE_ZONE2_ENTITY_ID = ("climate", f"{TEST_ATW_UNIT_ID}_zone_2")
TEST_SENSOR_ZONE2_TEMP = ("sensor", f"{TEST_ATW_UNIT_ID}_zone_2_temperature")


def create_mock_atw_unit(
    unit_id: str = TEST_ATW_UNIT_ID,
    name: str = "Test ATW Unit",
    power: bool = True,
    tank_water_temperature: float | None = 48.5,
    set_tank_water_temperature: float | None = 50.0,
    forced_hot_water_mode: bool = False,
    room_temperature_zone1: float | None = 20.0,
    set_temperature_zone1: float | None = 21.0,
    operation_mode_zone1: str = "HeatRoomTemperature",
    operation_status: str = "Stop",
    is_in_error: bool = False,
    error_code: str | None = None,
    ftc_model: int = 6,
    has_zone2: bool = False,
    has_boiler: bool = False,
    in_standby_mode: bool = False,
    has_energy_meter: bool = False,
    has_cooling_mode: bool = False,
    operation_mode_zone2: str | None = None,
    set_temperature_zone2: float | None = None,
    room_temperature_zone2: float | None = None,
    energy_consumed: float | None = None,
    energy_produced: float | None = None,
    cop: float | None = None,
    outdoor_temp_reading: Reading | None = None,
    has_outdoor_temp_sensor: bool = False,
    outdoor_temp_last_error: str | None = None,
    time_zone: str | None = None,
) -> "AirToWaterUnit":
    """Create a mock AirToWaterUnit for testing.

    Uses real model class with realistic data. All parameters can be customized
    to test different scenarios (error states, forced DHW, energy monitoring, etc.).
    """
    from custom_components.melcloudhome.api.models_atw import (
        AirToWaterCapabilities,
        AirToWaterUnit,
    )

    # Set sensible Zone 2 defaults if enabled but fields not specified
    if has_zone2 and operation_mode_zone2 is None:
        operation_mode_zone2 = "HeatRoomTemperature"
    if has_zone2 and set_temperature_zone2 is None:
        set_temperature_zone2 = 21.0
    if has_zone2 and room_temperature_zone2 is None:
        room_temperature_zone2 = 20.0

    return AirToWaterUnit(
        id=unit_id,
        name=name,
        power=power,
        in_standby_mode=in_standby_mode,
        tank_water_temperature=tank_water_temperature,
        set_tank_water_temperature=set_tank_water_temperature,
        forced_hot_water_mode=forced_hot_water_mode,
        room_temperature_zone1=room_temperature_zone1,
        set_temperature_zone1=set_temperature_zone1,
        operation_mode_zone1=operation_mode_zone1,
        operation_mode_zone2=operation_mode_zone2,
        set_temperature_zone2=set_temperature_zone2,
        room_temperature_zone2=room_temperature_zone2,
        operation_status=operation_status,
        is_in_error=is_in_error,
        error_code=error_code,
        time_zone=time_zone,
        ftc_model=ftc_model,
        energy_consumed=energy_consumed,
        energy_produced=energy_produced,
        cop=cop,
        outdoor_temp_reading=outdoor_temp_reading,
        has_outdoor_temp_sensor=has_outdoor_temp_sensor,
        outdoor_temp_last_error=outdoor_temp_last_error,
        capabilities=AirToWaterCapabilities(
            has_zone2=has_zone2,
            has_boiler=has_boiler,
            has_heat_zone2=has_zone2,
            has_thermostat_zone2=has_zone2,
            has_estimated_energy_consumption=has_energy_meter,
            has_estimated_energy_production=has_energy_meter,
            has_cooling_mode=has_cooling_mode,
        ),
    )


def create_mock_atw_building(
    building_id: str = TEST_ATW_BUILDING_ID,
    name: str = "Test Building",
    units: list | None = None,
) -> "Building":
    """Create a mock Building with ATW units for testing."""
    from custom_components.melcloudhome.api.models import Building

    if units is None:
        units = [create_mock_atw_unit()]
    return Building(id=building_id, name=name, air_to_water_units=units)


def create_mock_atw_user_context(buildings: list | None = None) -> "UserContext":
    """Create a mock UserContext with ATW buildings for testing."""
    from custom_components.melcloudhome.api.models import UserContext

    if buildings is None:
        buildings = [create_mock_atw_building()]
    return UserContext(buildings=buildings)


def create_mock_atw_energy_report(consumed_kwh: float, produced_kwh: float) -> dict:
    """A parsed get_energy_report result holding one hour of ATW energy."""
    hour = "2026-01-18 10:00:00.000000000"
    return {
        "consumed": [{"time": hour, "value": str(consumed_kwh)}],
        "produced": [{"time": hour, "value": str(produced_kwh)}],
    }


@pytest.fixture
async def setup_atw_integration(hass: "HomeAssistant") -> "MockConfigEntry":
    """Set up the integration with mocked ATW API client.

    Follows HA best practices:
    - Mocks at API boundary (MELCloudHomeClient)
    - Sets up through core interface (hass.config_entries.async_setup)
    - Returns config entry for test use
    - Mock persists across coordinator refresh cycles

    Use this fixture in ATW tests to ensure mock data persists correctly.
    For custom mock data, use setup_atw_integration_custom() factory.
    """
    from homeassistant.const import CONF_EMAIL, CONF_PASSWORD

    from custom_components.melcloudhome.const import DOMAIN

    from .ha_testing import MockConfigEntry

    mock_context = create_mock_atw_user_context()

    with patch(MOCK_CLIENT_PATH) as mock_client_class:
        mock_client = mock_client_class.return_value
        mock_client.login = AsyncMock()
        mock_client.close = AsyncMock()
        mock_client.get_user_context = AsyncMock(return_value=mock_context)
        # Unconfigured, the MagicMock raises inside the Wi-Fi tracker, and its
        # warning matches the outdoor-temperature tests' "keep its previous
        # value" filter. Tests that need a reading set it.
        mock_client.get_wifi_signal = AsyncMock(return_value=None)
        type(mock_client).is_authenticated = PropertyMock(return_value=True)

        # Mock ATW control client (composition pattern)
        mock_client.atw = MagicMock()
        mock_client.atw.set_power = AsyncMock()
        mock_client.atw.set_temperature_zone1 = AsyncMock()
        mock_client.atw.set_mode_zone1 = AsyncMock()
        mock_client.atw.set_dhw_temperature = AsyncMock()
        mock_client.atw.set_forced_hot_water = AsyncMock()

        entry = MockConfigEntry(
            domain=DOMAIN,
            data={CONF_EMAIL: "test@example.com", CONF_PASSWORD: "password"},
            unique_id="test@example.com",
        )
        entry.add_to_hass(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        return entry


@contextmanager
def patched_client(mock_context: Any) -> Iterator[Any]:
    """Patch MELCloudHomeClient for as long as the block runs.

    Use it directly when a test reloads, removes or re-adds the entry: each
    setup builds a new client, so the patch must outlive the first setup.
    """
    with patch(MOCK_CLIENT_PATH) as mock_client_class:
        mock_client = mock_client_class.return_value
        mock_client.login = AsyncMock()
        mock_client.close = AsyncMock()
        mock_client.get_user_context = AsyncMock(return_value=mock_context)
        # Unconfigured, the MagicMock raises inside the Wi-Fi tracker, and its
        # warning matches the outdoor-temperature tests' "keep its previous
        # value" filter. Tests that need a reading set it.
        mock_client.get_wifi_signal = AsyncMock(return_value=None)
        type(mock_client).is_authenticated = PropertyMock(return_value=True)
        yield mock_client


def create_mock_entry(options: dict[str, Any] | None = None) -> "MockConfigEntry":
    """A config entry for the test account, not yet added to hass."""
    from homeassistant.const import CONF_EMAIL, CONF_PASSWORD

    from custom_components.melcloudhome.const import DOMAIN

    from .ha_testing import MockConfigEntry

    return MockConfigEntry(
        domain=DOMAIN,
        data={CONF_EMAIL: "test@example.com", CONF_PASSWORD: "password"},
        options=options or {},
        unique_id="test@example.com",
    )


async def _setup_integration_custom(
    hass: "HomeAssistant",
    mock_context: Any,
    *,
    configure_client: Callable[..., None] | None = None,
    options: dict[str, Any] | None = None,
) -> "tuple[MockConfigEntry, Any]":
    with patched_client(mock_context) as mock_client:
        if configure_client is not None:
            configure_client(mock_client)

        entry = create_mock_entry(options)
        entry.add_to_hass(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        return entry, mock_client


async def setup_atw_integration_custom(
    hass: "HomeAssistant",
    mock_context: Any,
    *,
    configure_client: Callable[..., None] | None = None,
    options: dict[str, Any] | None = None,
) -> "tuple[MockConfigEntry, Any]":
    """Set up ATW integration with a custom mock context.

    Returns (entry, mock_client). Capture mock_client to configure mocks or
    assert on calls after setup. Use configure_client for pre-setup mock wiring.
    """
    return await _setup_integration_custom(
        hass, mock_context, configure_client=configure_client, options=options
    )


# =============================================================================
# ATA (Air-to-Air) test helpers
# =============================================================================

TEST_ATA_UNIT_ID = "a1b2c3d4-5678-9abc-def0-123456789abc"
TEST_ATA_BUILDING_ID = "building-ata-test-id"


def create_mock_ata_unit(
    unit_id: str = TEST_ATA_UNIT_ID,
    name: str = "Test Unit",
    power: bool = True,
    operation_mode: str = "Heat",
    set_temperature: float | None = 21.0,
    room_temperature: float | None = 20.0,
    set_fan_speed: str | None = "Auto",
    actual_fan_speed: str | None = "Two",
    vane_vertical: str | None = "Auto",
    vane_horizontal: str | None = "Auto",
    in_standby_mode: bool = False,
    is_in_error: bool = False,
    error_code: str | None = None,
    has_energy_meter: bool = False,
    energy_consumed: float | None = None,
    has_outdoor_sensor: bool = False,
    outdoor_temp_reading: Reading | None = None,
    frost_protection: "ProtectionModeState | None" = None,
    overheat_protection: "ProtectionModeState | None" = None,
    holiday_mode: "ProtectionModeState | None" = None,
    number_of_fan_speeds: int = 5,
    has_swing: bool = True,
    has_air_direction: bool = True,
    capabilities: "AirToAirCapabilities | None" = None,
) -> "AirToAirUnit":
    """Create a mock AirToAirUnit for testing."""
    from custom_components.melcloudhome.api.models_ata import (
        AirToAirCapabilities,
        AirToAirUnit,
    )

    return AirToAirUnit(
        id=unit_id,
        name=name,
        power=power,
        operation_mode=operation_mode,
        set_temperature=set_temperature,
        room_temperature=room_temperature,
        set_fan_speed=set_fan_speed,
        actual_fan_speed=actual_fan_speed,
        vane_vertical_direction=vane_vertical,
        vane_horizontal_direction=vane_horizontal,
        in_standby_mode=in_standby_mode,
        is_in_error=is_in_error,
        error_code=error_code,
        time_zone=None,
        capabilities=capabilities
        or AirToAirCapabilities(
            has_energy_consumed_meter=has_energy_meter,
            number_of_fan_speeds=number_of_fan_speeds,
            has_swing=has_swing,
            has_air_direction=has_air_direction,
        ),
        energy_consumed=energy_consumed,
        has_outdoor_temp_sensor=has_outdoor_sensor,
        outdoor_temp_reading=outdoor_temp_reading,
        frost_protection=frost_protection,
        overheat_protection=overheat_protection,
        holiday_mode=holiday_mode,
    )


def create_mock_ata_building(
    building_id: str = TEST_ATA_BUILDING_ID,
    name: str = "Test Building",
    units: list | None = None,
) -> "Building":
    """Create a mock Building with ATA units for testing."""
    from custom_components.melcloudhome.api.models import Building

    if units is None:
        units = [create_mock_ata_unit()]
    return Building(id=building_id, name=name, air_to_air_units=units)


def create_mock_ata_user_context(buildings: list | None = None) -> "UserContext":
    """Create a mock UserContext with ATA buildings for testing."""
    from custom_components.melcloudhome.api.models import UserContext

    if buildings is None:
        buildings = [create_mock_ata_building()]
    return UserContext(buildings=buildings)


def create_mock_ata_energy_context() -> "UserContext":
    """Create a mock UserContext with one energy-capable ATA unit.

    Convenience wrapper for the common energy coordinator test setup.
    """
    return create_mock_ata_user_context(
        [create_mock_ata_building(units=[create_mock_ata_unit(has_energy_meter=True)])]
    )


async def setup_ata_integration_custom(
    hass: "HomeAssistant",
    mock_context: Any,
    *,
    configure_client: Callable[..., None] | None = None,
    options: dict[str, Any] | None = None,
) -> "tuple[MockConfigEntry, Any]":
    """Set up ATA integration with a custom mock context.

    Returns (entry, mock_client). Capture mock_client to configure mocks or
    assert on calls after setup. Use configure_client for pre-setup mock wiring.
    """
    return await _setup_integration_custom(
        hass, mock_context, configure_client=configure_client, options=options
    )


# =============================================================================
# WebSocket test fakes (shared by binary sensor + diagnostics tests)
# =============================================================================


class OpenFakeWS:
    """Fake aiohttp WebSocket: yields queued frames, then stays open."""

    def __init__(self, frames: list[Any]) -> None:
        self._frames = list(frames)

    async def __aenter__(self) -> "OpenFakeWS":
        return self

    async def __aexit__(self, *_exc: object) -> bool:
        return False

    def __aiter__(self) -> "OpenFakeWS":
        return self

    async def __anext__(self) -> Any:
        if self._frames:
            return self._frames.pop(0)
        await asyncio.Event().wait()  # block until the task is cancelled
        raise StopAsyncIteration


def ws_text_frame(unit_id: str) -> MagicMock:
    """Build a TEXT frame carrying one unitStateChanged delta."""
    msg = MagicMock()
    msg.type = aiohttp.WSMsgType.TEXT
    msg.data = json.dumps(
        [
            {
                "messageType": "unitStateChanged",
                "Data": {"id": unit_id, "settings": [{"name": "Power"}]},
            }
        ]
    )
    return msg


def wire_connected_ws(client: MagicMock, frames: list[Any]) -> None:
    """Make the mocked client's WS path connect successfully."""
    session = MagicMock()
    session.ws_connect = MagicMock(return_value=OpenFakeWS(frames))
    client.async_get_ws_hash = AsyncMock(return_value="HASH123")
    client.async_ws_session = AsyncMock(return_value=session)
    type(client).ws_host = "wss://example.invalid"
