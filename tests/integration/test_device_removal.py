"""Manual device deletion through HA's real device-registry websocket API."""

from unittest.mock import AsyncMock

import pytest
from homeassistant.components.config import device_registry
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from custom_components.melcloudhome.api.models import Building, UserContext
from custom_components.melcloudhome.const import DOMAIN

from .conftest import (
    create_mock_ata_unit,
    create_mock_atw_unit,
    create_mock_entry,
    entity_id_for,
    find_entity_id,
    patched_client,
)

LIVE_ATA = "11111111-1111-1111-1111-111111111111"
LIVE_ATW = "22222222-2222-2222-2222-222222222222"
OLD_ATA = "33333333-3333-3333-3333-333333333333"
OLD_ATW = "44444444-4444-4444-4444-444444444444"


def _context(*, with_old: bool = False) -> UserContext:
    ata = [create_mock_ata_unit(unit_id=LIVE_ATA, name="Current AC")]
    atw = [create_mock_atw_unit(unit_id=LIVE_ATW, name="Current heat pump")]
    buildings = [Building(id="home", name="Home", air_to_air_units=ata)]
    buildings.append(
        Building(id="shared", name="Shared", is_guest=True, air_to_water_units=atw)
    )
    if with_old:
        ata.append(create_mock_ata_unit(unit_id=OLD_ATA, name="Old AC"))
        atw.append(create_mock_atw_unit(unit_id=OLD_ATW, name="Old heat pump"))
    return UserContext(buildings=buildings)


def _device(hass: HomeAssistant, unit_id: str) -> dr.DeviceEntry:
    registry = dr.async_get(hass)
    return next(
        device
        for entry in hass.config_entries.async_entries(DOMAIN)
        for device in dr.async_entries_for_config_entry(registry, entry.entry_id)
        if (DOMAIN, unit_id) in device.identifiers
    )


async def _remove(ws, entry, device: dr.DeviceEntry):
    # The current HA frontend uses /remove; the supported HA floor uses the
    # earlier remove_config_entry command. Test each through its real API.
    if hasattr(device, "config_entry_id"):
        payload = {"type": "config/device_registry/remove", "device_id": device.id}
    else:
        payload = {
            "type": "config/device_registry/remove_config_entry",
            "config_entry_id": entry.entry_id,
            "device_id": device.id,
        }
    await ws.send_json_auto_id(payload)
    return await ws.receive_json()


@pytest.fixture
async def removal_setup(hass: HomeAssistant, hass_ws_client):
    """Setup real HA integration initially with current and old devices."""
    device_registry.async_setup(hass)
    ws = await hass_ws_client(hass)
    with patched_client(_context(with_old=True)) as client:
        client.async_get_ws_hash = AsyncMock(side_effect=RuntimeError("down"))
        entry = create_mock_entry()
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        for unit_id in (OLD_ATA, OLD_ATW, LIVE_ATA, LIVE_ATW):
            _device(hass, unit_id)
        # Both old units disappear from MELCloud, but their HA registrations
        # persist until the user asks for individual removal.
        client.get_user_context.return_value = _context()
        await hass.services.async_call(DOMAIN, "force_refresh", {}, blocking=True)
        await hass.async_block_till_done()
        yield ws, entry


@pytest.mark.parametrize("old_id", [OLD_ATA, OLD_ATW])
async def test_obsolete_unit_removal_preserves_other_devices(
    hass, removal_setup, old_id
):
    ws, entry = removal_setup
    old = _device(hass, old_id)
    live = _device(hass, LIVE_ATA)
    dr.async_get(hass).async_update_device(live.id, name_by_user="My AC")
    live_entity = entity_id_for(hass, ("climate", LIVE_ATA))
    before_state = hass.states.get(live_entity).state
    old_key = ("climate", old_id if old_id == OLD_ATA else f"{old_id}_zone_1")
    old_entity = entity_id_for(hass, old_key)

    response = await _remove(ws, entry, old)
    await hass.async_block_till_done()

    assert response["success"], response
    assert dr.async_get(hass).async_get(old.id) is None
    assert find_entity_id(hass, old_key) is None
    assert hass.states.get(old_entity) is None
    assert _device(hass, LIVE_ATA).name_by_user == "My AC"
    _device(hass, LIVE_ATW)
    _device(hass, OLD_ATW if old_id == OLD_ATA else OLD_ATA)
    _device(hass, entry.entry_id)
    assert hass.states.get(live_entity).state == before_state
    assert entry.state is ConfigEntryState.LOADED


@pytest.mark.parametrize("live_id", [LIVE_ATA, LIVE_ATW, "account"])
async def test_current_or_account_device_cannot_be_removed(
    hass, removal_setup, live_id
):
    ws, entry = removal_setup
    device = _device(hass, entry.entry_id if live_id == "account" else live_id)
    response = await _remove(ws, entry, device)
    assert not response["success"], response
    assert dr.async_get(hass).async_get(device.id) is not None
