"""Tests for MELCloud Home integration setup.

These tests need an HA test package (pytest-homeassistant on the latest HA,
pytest-homeassistant-custom-component on the floor),
which provides mock Home Assistant fixtures. They run in Docker or CI.

Run with: make test-integration
"""

import inspect
import re
from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, PropertyMock, patch

import pytest
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.util import dt as dt_util

from custom_components.melcloudhome.api.exceptions import (
    ApiError,
    AuthenticationError,
    ServiceUnavailableError,
)
from custom_components.melcloudhome.const import CONF_ENABLE_WEBSOCKET, DOMAIN

from .conftest import (
    create_mock_ata_unit,
    create_mock_atw_unit,
    create_mock_entry,
    patched_client,
)
from .ha_testing import MockConfigEntry, async_fire_time_changed

# Mock where the name is looked up, not where it's defined
# __init__.py IS the melcloudhome module (not __init__ submodule)
MOCK_CLIENT_PATH = "custom_components.melcloudhome.MELCloudHomeClient"


def _create_mock_user_context() -> MagicMock:
    """Create a mock UserContext with empty buildings."""
    context = MagicMock()
    context.buildings = []
    return context


@pytest.mark.asyncio
async def test_force_refresh_service_registered(
    hass: HomeAssistant,
) -> None:
    """Test force refresh service is registered on setup."""
    with patch(MOCK_CLIENT_PATH) as mock_client:
        client = mock_client.return_value
        client.get_wifi_signal = AsyncMock(return_value=None)
        client.login = AsyncMock()
        client.close = AsyncMock()
        client.get_user_context = AsyncMock(return_value=_create_mock_user_context())
        # is_authenticated is a @property - use PropertyMock
        type(client).is_authenticated = PropertyMock(return_value=True)

        entry = MockConfigEntry(
            domain=DOMAIN,
            data={CONF_EMAIL: "test@example.com", CONF_PASSWORD: "password"},
            unique_id="test@example.com",
        )
        entry.add_to_hass(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        # Verify service registered
        assert hass.services.has_service(DOMAIN, "force_refresh")


@pytest.mark.asyncio
async def test_force_refresh_service_unregistered_on_last_unload(
    hass: HomeAssistant,
) -> None:
    """Test force refresh service is unregistered when last entry unloaded."""
    with patch(MOCK_CLIENT_PATH) as mock_client:
        client = mock_client.return_value
        client.get_wifi_signal = AsyncMock(return_value=None)
        client.login = AsyncMock()
        client.close = AsyncMock()
        client.get_user_context = AsyncMock(return_value=_create_mock_user_context())
        # is_authenticated is a @property - use PropertyMock
        type(client).is_authenticated = PropertyMock(return_value=True)

        entry = MockConfigEntry(
            domain=DOMAIN,
            data={CONF_EMAIL: "test@example.com", CONF_PASSWORD: "password"},
            unique_id="test@example.com",
        )
        entry.add_to_hass(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        assert hass.services.has_service(DOMAIN, "force_refresh")

        # Unload entry
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()

        # Verify service unregistered
        assert not hass.services.has_service(DOMAIN, "force_refresh")


@pytest.mark.asyncio
async def test_token_only_data_updates_do_not_reload(
    hass: HomeAssistant,
) -> None:
    """A token-only data write must not reload the entry.

    Regression guard: an update listener fires on any entry change, so
    persisting refreshed tokens (``_persist_tokens`` writes ``entry.data``) used
    to reload the whole integration on every token refresh. The integration
    must not register update listeners (options reloads go through
    ``OptionsFlowWithReload`` instead).
    """
    with patch(MOCK_CLIENT_PATH) as mock_client:
        client = mock_client.return_value
        client.get_wifi_signal = AsyncMock(return_value=None)
        client.login = AsyncMock()
        client.close = AsyncMock()
        client.get_user_context = AsyncMock(return_value=_create_mock_user_context())
        type(client).is_authenticated = PropertyMock(return_value=True)

        entry = MockConfigEntry(
            domain=DOMAIN,
            data={CONF_EMAIL: "test@example.com", CONF_PASSWORD: "password"},
            options={CONF_ENABLE_WEBSOCKET: False},
            unique_id="test@example.com",
        )
        entry.add_to_hass(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        # No update listener may be registered: HA fires them on data writes
        # too, and OptionsFlowWithReload refuses to work alongside them.
        assert not entry.update_listeners

        with patch.object(
            hass.config_entries, "async_reload", new=AsyncMock()
        ) as mock_reload:
            # Simulate _persist_tokens: options unchanged, only data changes.
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, "access_token": "rotated"}
            )
            await hass.async_block_till_done()

            mock_reload.assert_not_called()


@pytest.mark.asyncio
async def test_options_flow_change_reloads_entry(
    hass: HomeAssistant,
) -> None:
    """Completing the options flow with a change must reload the entry."""
    from custom_components.melcloudhome.const import CONF_ENABLE_WEBSOCKET

    with patch(MOCK_CLIENT_PATH) as mock_client:
        client = mock_client.return_value
        client.get_wifi_signal = AsyncMock(return_value=None)
        client.login = AsyncMock()
        client.close = AsyncMock()
        client.get_user_context = AsyncMock(return_value=_create_mock_user_context())
        type(client).is_authenticated = PropertyMock(return_value=True)

        entry = MockConfigEntry(
            domain=DOMAIN,
            data={CONF_EMAIL: "test@example.com", CONF_PASSWORD: "password"},
            options={CONF_ENABLE_WEBSOCKET: False},
            unique_id="test@example.com",
        )
        entry.add_to_hass(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        with patch.object(
            hass.config_entries, "async_reload", new=AsyncMock()
        ) as mock_reload:
            result = await hass.config_entries.options.async_init(entry.entry_id)
            await hass.config_entries.options.async_configure(
                result["flow_id"], user_input={CONF_ENABLE_WEBSOCKET: True}
            )
            await hass.async_block_till_done()

            assert entry.options == {CONF_ENABLE_WEBSOCKET: True}
            mock_reload.assert_called_once_with(entry.entry_id)


@pytest.mark.asyncio
async def test_websocket_runs_by_default(hass: HomeAssistant) -> None:
    """An entry with no options starts the WebSocket accelerator (default on).

    Observed at the API boundary: the listener's first act is fetching the WS
    hash from the client.
    """
    with patch(MOCK_CLIENT_PATH) as mock_client:
        client = mock_client.return_value
        client.get_wifi_signal = AsyncMock(return_value=None)
        client.login = AsyncMock()
        client.close = AsyncMock()
        client.get_user_context = AsyncMock(return_value=_create_mock_user_context())
        # Fail the hash fetch so the listener parks in backoff instead of
        # flailing against the mock; the await itself proves it started.
        client.async_get_ws_hash = AsyncMock(side_effect=RuntimeError("stop"))
        type(client).is_authenticated = PropertyMock(return_value=True)

        entry = MockConfigEntry(
            domain=DOMAIN,
            data={CONF_EMAIL: "test@example.com", CONF_PASSWORD: "password"},
            unique_id="test@example.com",
        )
        entry.add_to_hass(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        client.async_get_ws_hash.assert_awaited()


@pytest.mark.asyncio
async def test_websocket_opt_out_respected(hass: HomeAssistant) -> None:
    """An explicit enable_websocket=False keeps the listener off."""
    from custom_components.melcloudhome.const import CONF_ENABLE_WEBSOCKET

    with patch(MOCK_CLIENT_PATH) as mock_client:
        client = mock_client.return_value
        client.get_wifi_signal = AsyncMock(return_value=None)
        client.login = AsyncMock()
        client.close = AsyncMock()
        client.get_user_context = AsyncMock(return_value=_create_mock_user_context())
        client.async_get_ws_hash = AsyncMock()
        type(client).is_authenticated = PropertyMock(return_value=True)

        entry = MockConfigEntry(
            domain=DOMAIN,
            data={CONF_EMAIL: "test@example.com", CONF_PASSWORD: "password"},
            options={CONF_ENABLE_WEBSOCKET: False},
            unique_id="test@example.com",
        )
        entry.add_to_hass(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        client.async_get_ws_hash.assert_not_awaited()


# =============================================================================
# Device names (#403, ADR-030): the unit's name, written once at creation.
# The integration never writes name_by_user; the label is the user's.
# =============================================================================

DINING_ID = "abc12345-1234-5678-9abc-def123456789"


def _context_with(*buildings: Any) -> Any:
    from custom_components.melcloudhome.api.models import UserContext

    return UserContext(buildings=list(buildings))


def _building(name: str, ata: list, atw: list | None = None) -> Any:
    from custom_components.melcloudhome.api.models import Building

    return Building(
        id=f"building-{name.lower().replace(' ', '-')}",
        name=name,
        air_to_air_units=ata,
        air_to_water_units=atw or [],
    )


def _device(hass: HomeAssistant, entry: Any, unit_id: str) -> Any:
    from homeassistant.helpers import device_registry as dr

    return next(
        d
        for d in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
        if (DOMAIN, unit_id) in d.identifiers
    )


async def _set_up(hass: HomeAssistant, entry: Any) -> None:
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _reload(hass: HomeAssistant, entry: Any) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()


@pytest.mark.asyncio
async def test_new_devices_are_named_after_their_units(hass: HomeAssistant) -> None:
    """Each new device gets its unit's name and no label (ATA and ATW)."""
    ids = {
        "11111111-1111-1111-1111-111111111111": "Dining Room",
        "22222222-2222-2222-2222-222222222222": "Living Room",
        "33333333-3333-3333-3333-333333333333": "Heat Pump",
    }
    ata = [create_mock_ata_unit(unit_id=u, name=n) for u, n in list(ids.items())[:2]]
    atw = [
        create_mock_atw_unit(
            unit_id="33333333-3333-3333-3333-333333333333", name="Heat Pump"
        )
    ]
    with patched_client(_context_with(_building("Test Home", ata, atw))):
        entry = create_mock_entry()
        entry.add_to_hass(hass)
        await _set_up(hass, entry)

    for unit_id, name in ids.items():
        device = _device(hass, entry, unit_id)
        assert (device.name, device.name_by_user) == (name, None)


@pytest.mark.asyncio
async def test_user_label_survives_reloads(hass: HomeAssistant) -> None:
    """A label the user sets stays through reloads.

    This only guards against a one-way label write: the old erase-and-restore
    also put labels back, so it is not evidence that the erase is gone.
    """
    from homeassistant.helpers import device_registry as dr

    context = _context_with(
        _building(
            "Test Home", [create_mock_ata_unit(unit_id=DINING_ID, name="Dining Room")]
        )
    )
    with patched_client(context):
        entry = create_mock_entry()
        entry.add_to_hass(hass)
        await _set_up(hass, entry)
        device = _device(hass, entry, DINING_ID)
        dr.async_get(hass).async_update_device(device.id, name_by_user="My Custom Name")
        await _reload(hass, entry)
        await _reload(hass, entry)

    device = _device(hass, entry, DINING_ID)
    assert (device.name, device.name_by_user) == ("Dining Room", "My Custom Name")


@pytest.mark.asyncio
async def test_reset_label_shows_the_device_name(hass: HomeAssistant) -> None:
    """A label the user clears stays clear: entities show the device name."""
    from homeassistant.helpers import device_registry as dr, entity_registry as er

    context = _context_with(
        _building(
            "Test Home", [create_mock_ata_unit(unit_id=DINING_ID, name="Dining Room")]
        )
    )
    with patched_client(context):
        entry = create_mock_entry()
        entry.add_to_hass(hass)
        await _set_up(hass, entry)
        devices = dr.async_get(hass)
        device = _device(hass, entry, DINING_ID)
        devices.async_update_device(device.id, name_by_user="Temporary")
        devices.async_update_device(device.id, name_by_user=None)
        await _reload(hass, entry)

    assert _device(hass, entry, DINING_ID).name_by_user is None
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{DINING_ID}_room_temperature"
    )
    state = hass.states.get(entity_id)
    assert state.attributes["friendly_name"] == "Dining Room Room temperature"


@pytest.mark.asyncio
async def test_readd_restores_label_and_area_and_names_device_after_unit(
    hass: HomeAssistant,
) -> None:
    """Re-adding an entry whose devices came from an older version.

    HA keeps a deleted device's label and area (not its name) and restores
    them when the device comes back; the name becomes the unit's name.
    """
    from homeassistant.helpers import area_registry as ar, device_registry as dr

    context = _context_with(
        _building(
            "Test Home", [create_mock_ata_unit(unit_id=DINING_ID, name="Dining Room")]
        )
    )
    area = ar.async_get(hass).async_get_or_create("Dining")
    with patched_client(context):
        entry = create_mock_entry()
        entry.add_to_hass(hass)
        # What older versions left: a short-ID name, plus the user's label and area.
        devices = dr.async_get(hass)
        old = devices.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, DINING_ID)},
            name="melcloudhome_abc1_6789",
            manufacturer="Mitsubishi Electric",
        )
        devices.async_update_device(old.id, name_by_user="Dining AC", area_id=area.id)
        await _set_up(hass, entry)
        assert _device(hass, entry, DINING_ID).name == "melcloudhome_abc1_6789"

        await hass.config_entries.async_remove(entry.entry_id)
        await hass.async_block_till_done()

        entry = create_mock_entry()
        entry.add_to_hass(hass)
        await _set_up(hass, entry)

    device = _device(hass, entry, DINING_ID)
    assert (device.name, device.name_by_user, device.area_id) == (
        "Dining Room",
        "Dining AC",
        area.id,
    )


@pytest.mark.asyncio
async def test_existing_install_gaining_a_unit_names_only_the_new_device(
    hass: HomeAssistant,
) -> None:
    """One known device and one new unit in the same setup (the discovery reload).

    The known device keeps its name, label and area and only gains its serial
    number; the new device is named after its unit.
    """
    from homeassistant.helpers import area_registry as ar, device_registry as dr

    new_id = "22222222-2222-2222-2222-222222222222"
    context = _context_with(
        _building(
            "Test Home",
            [
                create_mock_ata_unit(unit_id=DINING_ID, name="Dining Room"),
                create_mock_ata_unit(unit_id=new_id, name="Living Room"),
            ],
        )
    )
    area = ar.async_get(hass).async_get_or_create("Test Home")
    entry = create_mock_entry()
    entry.add_to_hass(hass)
    devices = dr.async_get(hass)
    old = devices.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, DINING_ID)},
        name="melcloudhome_abc1_6789",
        manufacturer="Mitsubishi Electric",
        model="Air-to-Air Heat Pump (via MELCloud Home)",
    )
    devices.async_update_device(
        old.id, name_by_user="Test Home Dining Room", area_id=area.id
    )
    await hass.async_block_till_done()
    updates: list = []
    hass.bus.async_listen(
        dr.EVENT_DEVICE_REGISTRY_UPDATED,
        lambda event: (
            updates.append(event.data) if event.data["action"] == "update" else None
        ),
    )

    with patched_client(context):
        await _set_up(hass, entry)

    known = _device(hass, entry, DINING_ID)
    assert (known.name, known.name_by_user, known.area_id) == (
        "melcloudhome_abc1_6789",
        "Test Home Dining Room",
        area.id,
    )
    assert [set(u["changes"]) for u in updates if u["device_id"] == old.id] == [
        {"serial_number"}
    ]
    new = _device(hass, entry, new_id)
    assert (new.name, new.name_by_user, new.area_id) == ("Living Room", None, None)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "expected"),
    [
        # HA words a timeout itself from 2026.12; earlier versions leave it blank
        (TimeoutError(), r"timed out|TimeoutError"),
        (ServiceUnavailableError(503), r"HTTP 503"),
        (ApiError("Network error: no route"), r"Network error: no route"),
    ],
    ids=["timeout", "outage", "network"],
)
async def test_failed_first_refresh_shows_the_cause(
    hass: HomeAssistant, error: Exception, expected: str
) -> None:
    """The entry's retry reason names what went wrong (#449)."""
    with patched_client([]) as client:
        client.get_user_context = AsyncMock(side_effect=error)
        entry = create_mock_entry()
        entry.add_to_hass(hass)
        await _set_up(hass, entry)

        assert entry.state is ConfigEntryState.SETUP_RETRY
        assert re.search(expected, entry.reason or "", re.IGNORECASE)


@pytest.mark.asyncio
async def test_rejected_login_during_setup_starts_reauth(hass: HomeAssistant) -> None:
    """A rejected password asks the user to sign in instead of retrying."""
    with patched_client([]) as client:
        client.has_refresh_token = False
        client.get_user_context = AsyncMock(side_effect=AuthenticationError("expired"))
        client.login = AsyncMock(side_effect=AuthenticationError("rejected"))
        entry = create_mock_entry()
        entry.add_to_hass(hass)
        await _set_up(hass, entry)

        assert entry.state is ConfigEntryState.SETUP_ERROR
        flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
        assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


@pytest.mark.asyncio
async def test_refusal_after_a_good_login_retries_setup(hass: HomeAssistant) -> None:
    """Login worked during setup, so HA retries without asking for the password."""
    with patched_client([]) as client:
        client.has_refresh_token = False
        client.get_user_context = AsyncMock(side_effect=AuthenticationError("refused"))
        entry = create_mock_entry()
        entry.add_to_hass(hass)
        await _set_up(hass, entry)

        client.login.assert_awaited_once()
        assert entry.state is ConfigEntryState.SETUP_RETRY
        assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)


@pytest.mark.asyncio
async def test_refusals_after_a_good_login_keep_polling(hass: HomeAssistant) -> None:
    """Polling carries on until MELCloud accepts requests, with no password prompt."""
    with patched_client(_create_mock_user_context()) as client:
        entry = create_mock_entry({CONF_ENABLE_WEBSOCKET: False})
        entry.add_to_hass(hass)
        await _set_up(hass, entry)
        client.has_refresh_token = False
        client.get_user_context.side_effect = AuthenticationError("refused")

        async def poll(minutes: int) -> None:
            async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=minutes))
            await hass.async_block_till_done(wait_background_tasks=True)

        for minutes in (2, 4, 6):  # two failures are tolerated, the third is not
            await poll(minutes)
        assert client.login.await_count == 3
        assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)

        client.get_user_context.side_effect = None
        client.get_user_context.reset_mock()
        await poll(8)
        client.get_user_context.assert_awaited()


@pytest.mark.asyncio
@pytest.mark.skipif(
    "retry_after" not in inspect.signature(ConfigEntryNotReady.__init__).parameters,
    reason="this Home Assistant has no retry delay for setup",
)
async def test_outage_during_setup_waits_before_retrying(hass: HomeAssistant) -> None:
    """A 5xx during setup keeps the coordinator's 120 s delay."""
    with patched_client([]) as client:
        client.get_user_context = AsyncMock(side_effect=ServiceUnavailableError(503))
        # The WebSocket task never ends, so waiting on background tasks would hang
        entry = create_mock_entry({CONF_ENABLE_WEBSOCKET: False})
        entry.add_to_hass(hass)
        await _set_up(hass, entry)
        client.get_user_context.side_effect = None
        client.get_user_context.return_value = _create_mock_user_context()

        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=60))
        await hass.async_block_till_done(wait_background_tasks=True)
        assert entry.state is ConfigEntryState.SETUP_RETRY

        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=125))
        await hass.async_block_till_done(wait_background_tasks=True)
        assert entry.state is ConfigEntryState.LOADED
