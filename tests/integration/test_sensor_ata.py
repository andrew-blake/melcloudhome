"""Tests for MELCloud Home ATA sensor entities.

Tests cover sensor entity creation, state updates, and conditional creation.
Follows HA best practices: test observable behavior through hass.states, not internals.

Reference: docs/testing-best-practices.md
Run with: make test-integration
"""

from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.melcloudhome.api.models_ata import ProtectionModeState
from custom_components.melcloudhome.const import CONF_ENABLE_WEBSOCKET

from .conftest import (
    create_mock_ata_building,
    create_mock_ata_unit,
    create_mock_ata_user_context,
    entity_id_for,
    find_entity_id,
    setup_ata_integration_custom,
)

MOCK_STORE_PATH = "custom_components.melcloudhome.energy_tracker_base.Store"


def _create_mock_energy_response(wh_value: float) -> dict:
    return {
        "measureData": [
            {
                "measure": "cumulative_energy_consumed_since_last_upload",
                "unit": "Wh",
                "values": [{"time": "2025-01-15T10:00:00Z", "value": wh_value}],
            }
        ]
    }


@pytest.mark.asyncio
async def test_sensor_entity_creation(hass: HomeAssistant) -> None:
    """Test that all sensor entities are created correctly."""
    unit_with_energy = create_mock_ata_unit(has_energy_meter=True)
    mock_context = create_mock_ata_user_context(
        [create_mock_ata_building(units=[unit_with_energy])]
    )
    mock_energy_data = _create_mock_energy_response(5500.0)

    def configure(client: Any) -> None:
        client.get_energy_data = AsyncMock(return_value=mock_energy_data)

    with patch(MOCK_STORE_PATH) as mock_store_class:
        mock_store = mock_store_class.return_value
        mock_store.async_load = AsyncMock(return_value=None)
        mock_store.async_save = AsyncMock()

        await setup_ata_integration_custom(
            hass,
            mock_context,
            configure_client=configure,
            options={CONF_ENABLE_WEBSOCKET: False},
        )
        # The startup energy fetch is a background task.
        await hass.async_block_till_done(wait_background_tasks=True)

        temp_state = hass.states.get(
            entity_id_for(
                hass,
                ("sensor", "a1b2c3d4-5678-9abc-def0-123456789abc_room_temperature"),
            )
        )
        assert temp_state is not None
        assert float(temp_state.state) == 20.0
        assert temp_state.attributes["unit_of_measurement"] == "°C"
        assert temp_state.attributes["device_class"] == "temperature"

        wifi_state = hass.states.get(
            entity_id_for(
                hass, ("sensor", "a1b2c3d4-5678-9abc-def0-123456789abc_wifi_signal")
            )
        )
        assert wifi_state is not None
        assert wifi_state.attributes["unit_of_measurement"] == "dBm"
        assert wifi_state.attributes["device_class"] == "signal_strength"

        # translation_key must drive the name, not a title-cased fallback of
        # the entity key (regression test for #240)
        assert temp_state.attributes["friendly_name"].endswith("Room temperature")
        assert wifi_state.attributes["friendly_name"].endswith("WiFi signal")

        energy_state = hass.states.get(
            entity_id_for(
                hass, ("sensor", "a1b2c3d4-5678-9abc-def0-123456789abc_energy")
            )
        )
        assert energy_state is not None
        assert float(energy_state.state) == 0.0  # First init starts at 0
        assert energy_state.attributes["unit_of_measurement"] == "kWh"
        assert energy_state.attributes["device_class"] == "energy"


@pytest.mark.asyncio
async def test_energy_sensor_conditional_creation(hass: HomeAssistant) -> None:
    """Test that energy sensor is only created for units with energy meter capability."""
    unit_with_energy = create_mock_ata_unit(
        unit_id="aaaa1234-5678-9abc-def0-123456789999",
        name="Unit With Energy",
        has_energy_meter=True,
    )
    unit_without_energy = create_mock_ata_unit(
        unit_id="bbbb1234-5678-9abc-def0-123456788888",
        name="Unit Without Energy",
        has_energy_meter=False,
    )
    mock_context = create_mock_ata_user_context(
        [create_mock_ata_building(units=[unit_with_energy, unit_without_energy])]
    )
    mock_energy_data = _create_mock_energy_response(10000.0)

    def configure(client: Any) -> None:
        client.get_energy_data = AsyncMock(return_value=mock_energy_data)

    with patch(MOCK_STORE_PATH) as mock_store_class:
        mock_store = mock_store_class.return_value
        mock_store.async_load = AsyncMock(return_value=None)
        mock_store.async_save = AsyncMock()

        await setup_ata_integration_custom(
            hass,
            mock_context,
            configure_client=configure,
            options={CONF_ENABLE_WEBSOCKET: False},
        )
        # The startup energy fetch is a background task.
        await hass.async_block_till_done(wait_background_tasks=True)

        energy_state_1 = hass.states.get(
            entity_id_for(
                hass, ("sensor", "aaaa1234-5678-9abc-def0-123456789999_energy")
            )
        )
        assert energy_state_1 is not None
        assert float(energy_state_1.state) == 0.0

        assert (
            find_entity_id(
                hass, ("sensor", "bbbb1234-5678-9abc-def0-123456788888_energy")
            )
            is None
        )

        assert (
            hass.states.get(
                entity_id_for(
                    hass,
                    ("sensor", "aaaa1234-5678-9abc-def0-123456789999_room_temperature"),
                )
            )
            is not None
        )
        assert (
            hass.states.get(
                entity_id_for(
                    hass,
                    ("sensor", "bbbb1234-5678-9abc-def0-123456788888_room_temperature"),
                )
            )
            is not None
        )


@pytest.mark.asyncio
async def test_sensor_state_updates_on_refresh(hass: HomeAssistant) -> None:
    """Test that sensor values update when coordinator refreshes."""
    initial_unit = create_mock_ata_unit(room_temperature=20.0)
    initial_context = create_mock_ata_user_context(
        [create_mock_ata_building(units=[initial_unit])]
    )
    updated_unit = create_mock_ata_unit(room_temperature=22.0)
    updated_context = create_mock_ata_user_context(
        [create_mock_ata_building(units=[updated_unit])]
    )

    def configure(client: Any) -> None:
        client.get_user_context = AsyncMock(
            side_effect=[initial_context, updated_context]
        )

    await setup_ata_integration_custom(
        hass, initial_context, configure_client=configure
    )

    temp_state = hass.states.get(
        entity_id_for(
            hass, ("sensor", "a1b2c3d4-5678-9abc-def0-123456789abc_room_temperature")
        )
    )
    assert float(temp_state.state) == 20.0

    from custom_components.melcloudhome.const import DOMAIN

    await hass.services.async_call(DOMAIN, "force_refresh", {}, blocking=True)
    await hass.async_block_till_done()

    assert (
        float(
            hass.states.get(
                entity_id_for(
                    hass,
                    ("sensor", "a1b2c3d4-5678-9abc-def0-123456789abc_room_temperature"),
                )
            ).state
        )
        == 22.0
    )


@pytest.mark.asyncio
async def test_energy_sensor_availability(hass: HomeAssistant) -> None:
    """Test that energy sensor availability depends on data presence."""
    unit_with_energy = create_mock_ata_unit(has_energy_meter=True)
    mock_context = create_mock_ata_user_context(
        [create_mock_ata_building(units=[unit_with_energy])]
    )
    no_energy_data: dict = {"measureData": []}

    def configure(client: Any) -> None:
        client.get_energy_data = AsyncMock(return_value=no_energy_data)

    with patch(MOCK_STORE_PATH) as mock_store_class:
        mock_store = mock_store_class.return_value
        mock_store.async_load = AsyncMock(return_value=None)
        mock_store.async_save = AsyncMock()

        await setup_ata_integration_custom(
            hass, mock_context, configure_client=configure
        )

        energy_state = hass.states.get(
            entity_id_for(
                hass, ("sensor", "a1b2c3d4-5678-9abc-def0-123456789abc_energy")
            )
        )
        assert energy_state is not None
        assert energy_state.state == "unknown"

        temp_state = hass.states.get(
            entity_id_for(
                hass,
                ("sensor", "a1b2c3d4-5678-9abc-def0-123456789abc_room_temperature"),
            )
        )
        assert temp_state is not None
        assert float(temp_state.state) == 20.0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "empty_response",
    [
        pytest.param(None, id="304-none"),
        pytest.param({}, id="empty-body"),
        pytest.param({"measureData": []}, id="no-measure-data"),
        pytest.param({"measureData": [{"values": []}]}, id="no-values"),
    ],
)
async def test_idle_unit_shows_its_stored_total_after_a_restart(
    hass: HomeAssistant, empty_response: dict | None
) -> None:
    """An idle unit's stored total shows after a restart, not unknown (#343).

    MELCloud returns no hours for a unit that used no energy in the window.
    Every empty shape counts: no capture shows which one an idle unit gets.
    """
    unit = create_mock_ata_unit(has_energy_meter=True)
    mock_context = create_mock_ata_user_context(
        [create_mock_ata_building(units=[unit])]
    )
    # A total with no hour_values: a gate on hour_values (first-init) would
    # keep this unit unknown, so the test pins the membership gate.
    stored = {"cumulative": {unit.id: {"consumed": 13.5}}}

    def configure(client: Any) -> None:
        client.get_energy_data = AsyncMock(return_value=empty_response)

    with patch(MOCK_STORE_PATH) as mock_store_class:
        mock_store = mock_store_class.return_value
        mock_store.async_load = AsyncMock(return_value=stored)
        mock_store.async_save = AsyncMock()

        await setup_ata_integration_custom(
            hass,
            mock_context,
            configure_client=configure,
            options={CONF_ENABLE_WEBSOCKET: False},
        )
        # The first energy fetch is a background task (ADR-021).
        await hass.async_block_till_done(wait_background_tasks=True)

        state = hass.states.get(
            entity_id_for(
                hass, ("sensor", "a1b2c3d4-5678-9abc-def0-123456789abc_energy")
            )
        )
        assert state is not None
        assert state.state == "13.5"


@pytest.mark.asyncio
async def test_frost_protection_setpoint_sensors_only_when_configured(
    hass: HomeAssistant,
) -> None:
    """Test frost protection min/max sensors are only created when configured."""
    unit_with_frost = create_mock_ata_unit(
        unit_id="aaaa1234-5678-9abc-def0-123456789999",
        name="Unit With Frost",
        frost_protection=ProtectionModeState(
            enabled=True, active=False, min=10, max=12
        ),
    )
    unit_without_frost = create_mock_ata_unit(
        unit_id="bbbb1234-5678-9abc-def0-123456788888",
        name="Unit Without Frost",
    )
    mock_context = create_mock_ata_user_context(
        [create_mock_ata_building(units=[unit_with_frost, unit_without_frost])]
    )
    await setup_ata_integration_custom(hass, mock_context)

    min_state = hass.states.get(
        entity_id_for(
            hass,
            ("sensor", "aaaa1234-5678-9abc-def0-123456789999_frost_protection_min"),
        )
    )
    max_state = hass.states.get(
        entity_id_for(
            hass,
            ("sensor", "aaaa1234-5678-9abc-def0-123456789999_frost_protection_max"),
        )
    )
    assert min_state is not None
    assert float(min_state.state) == 10
    assert max_state is not None
    assert float(max_state.state) == 12

    assert (
        find_entity_id(
            hass,
            ("sensor", "bbbb1234-5678-9abc-def0-123456788888_frost_protection_min"),
        )
        is None
    )
    assert (
        find_entity_id(
            hass,
            ("sensor", "bbbb1234-5678-9abc-def0-123456788888_frost_protection_max"),
        )
        is None
    )


@pytest.mark.asyncio
async def test_overheat_protection_setpoint_sensors(hass: HomeAssistant) -> None:
    """Test overheat protection min/max sensors reflect the configured band."""
    unit = create_mock_ata_unit(
        overheat_protection=ProtectionModeState(
            enabled=True, active=False, min=35, max=37
        ),
    )
    mock_context = create_mock_ata_user_context(
        [create_mock_ata_building(units=[unit])]
    )
    await setup_ata_integration_custom(hass, mock_context)

    min_state = hass.states.get(
        entity_id_for(
            hass,
            ("sensor", "a1b2c3d4-5678-9abc-def0-123456789abc_overheat_protection_min"),
        )
    )
    max_state = hass.states.get(
        entity_id_for(
            hass,
            ("sensor", "a1b2c3d4-5678-9abc-def0-123456789abc_overheat_protection_max"),
        )
    )
    assert min_state is not None
    assert float(min_state.state) == 35
    assert max_state is not None
    assert float(max_state.state) == 37


@pytest.mark.asyncio
async def test_holiday_mode_date_sensors(hass: HomeAssistant) -> None:
    """Test holiday mode start/end date sensors expose the raw API strings."""
    unit = create_mock_ata_unit(
        holiday_mode=ProtectionModeState(
            enabled=True,
            active=False,
            start_date="2026-07-20T18:30:53.79",
            end_date="2026-07-22T12:00:00",
        ),
    )
    mock_context = create_mock_ata_user_context(
        [create_mock_ata_building(units=[unit])]
    )
    await setup_ata_integration_custom(hass, mock_context)

    start_state = hass.states.get(
        entity_id_for(
            hass,
            ("sensor", "a1b2c3d4-5678-9abc-def0-123456789abc_holiday_mode_start_date"),
        )
    )
    end_state = hass.states.get(
        entity_id_for(
            hass,
            ("sensor", "a1b2c3d4-5678-9abc-def0-123456789abc_holiday_mode_end_date"),
        )
    )
    assert start_state is not None
    assert start_state.state == "2026-07-20T18:30:53.79"
    assert end_state is not None
    assert end_state.state == "2026-07-22T12:00:00"


@pytest.mark.asyncio
async def test_sensors_created_when_values_absent_at_setup(hass: HomeAssistant) -> None:
    """Test room temperature and wifi signal survive a setup with no readings.

    Regression test. Creation used to fall back to the availability gate when a
    description had no should_create_fn, so a unit reporting no room temperature or
    RSSI at the moment of setup - an offline unit during a Home Assistant restart -
    permanently lost those entities until the integration was reloaded. A missing
    value must read as `unknown`, never suppress creation.
    """
    unit = create_mock_ata_unit(room_temperature=None)
    mock_context = create_mock_ata_user_context(
        [create_mock_ata_building(units=[unit])]
    )
    await setup_ata_integration_custom(hass, mock_context)

    for entity_id in (
        entity_id_for(
            hass, ("sensor", "a1b2c3d4-5678-9abc-def0-123456789abc_room_temperature")
        ),
        entity_id_for(
            hass, ("sensor", "a1b2c3d4-5678-9abc-def0-123456789abc_wifi_signal")
        ),
    ):
        state = hass.states.get(entity_id)
        assert state is not None, f"{entity_id} was not created"
        assert state.state == "unknown"


@pytest.mark.asyncio
async def test_actual_fan_speed_sensor(hass: HomeAssistant) -> None:
    """Test the sensor reports the running speed while fan_mode reads auto."""
    unit = create_mock_ata_unit(set_fan_speed="Auto", actual_fan_speed="Two")
    mock_context = create_mock_ata_user_context(
        [create_mock_ata_building(units=[unit])]
    )
    await setup_ata_integration_custom(hass, mock_context)

    state = hass.states.get(
        entity_id_for(
            hass, ("sensor", "a1b2c3d4-5678-9abc-def0-123456789abc_actual_fan_speed")
        )
    )
    assert state is not None
    assert state.state == "two"
    assert state.attributes["device_class"] == "enum"
    assert state.attributes["options"] == [
        "off",
        "one",
        "two",
        "three",
        "four",
        "five",
    ]
    # Shares the climate entity's vocabulary rather than the API's capitalisation.
    climate_state = hass.states.get(
        entity_id_for(hass, ("climate", "a1b2c3d4-5678-9abc-def0-123456789abc"))
    )
    assert climate_state is not None
    assert climate_state.attributes["fan_mode"] == "auto"


@pytest.mark.asyncio
async def test_actual_fan_speed_sensor_reports_off(hass: HomeAssistant) -> None:
    """Test a stopped fan reads "off": a real value, not a missing reading."""
    unit = create_mock_ata_unit(power=False, actual_fan_speed="Off")
    mock_context = create_mock_ata_user_context(
        [create_mock_ata_building(units=[unit])]
    )
    await setup_ata_integration_custom(hass, mock_context)

    state = hass.states.get(
        entity_id_for(
            hass, ("sensor", "a1b2c3d4-5678-9abc-def0-123456789abc_actual_fan_speed")
        )
    )
    assert state is not None
    assert state.state == "off"


@pytest.mark.asyncio
async def test_actual_fan_speed_sensor_created_when_absent(
    hass: HomeAssistant,
) -> None:
    """Test a missing value reads as `unknown` and never suppresses creation.

    Same rule as room temperature and RSSI (#219, #226).
    """
    unit = create_mock_ata_unit(actual_fan_speed=None)
    mock_context = create_mock_ata_user_context(
        [create_mock_ata_building(units=[unit])]
    )
    await setup_ata_integration_custom(hass, mock_context)

    state = hass.states.get(
        entity_id_for(
            hass, ("sensor", "a1b2c3d4-5678-9abc-def0-123456789abc_actual_fan_speed")
        )
    )
    assert state is not None
    assert state.state == "unknown"
