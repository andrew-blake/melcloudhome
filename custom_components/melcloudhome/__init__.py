"""The MELCloud Home integration.

NOTE: This module uses lazy imports (imports inside functions) for Home Assistant
modules to allow testing the API client independently. Home Assistant has strict
dependency pinning that conflicts with our aiohttp version, so HA is not installed
in the dev environment. Integration testing happens via deployment to actual HA.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.device_registry import DeviceEntry

    from .coordinator import MELCloudHomeCoordinator

from .api.client import MELCloudHomeClient

_LOGGER = logging.getLogger(__name__)


def _create_discovery_listener(  # noqa: C901
    hass: HomeAssistant,
    entry: ConfigEntry,
) -> Callable[[], None]:
    """Create a listener that detects new devices and triggers reload.

    NOTE: This must be a sync function - DataUpdateCoordinator calls
    listeners synchronously. Async work is scheduled via async_create_task.
    """
    from homeassistant.components import persistent_notification
    from homeassistant.config_entries import ConfigEntryState

    from .const import DOMAIN

    def _device_discovery_listener() -> None:  # noqa: C901
        """Check for new devices and reload if found."""
        try:
            entry_data = hass.data.get(DOMAIN, {}).get(entry.entry_id)
            if not entry_data:
                return

            coordinator = entry_data["coordinator"]
            known_ids: set[str] = entry_data["known_device_ids"]

            if not coordinator.data:
                return

            # Find current device IDs from API (both ATA and ATW)
            current_ids: set[str] = set()
            for building in coordinator.data.buildings:
                for unit in building.air_to_air_units:
                    current_ids.add(unit.id)
                for unit in building.air_to_water_units:
                    current_ids.add(unit.id)

            # Detect new devices
            new_device_ids = current_ids - known_ids

            if new_device_ids:
                # Get names of new devices (check both ATA and ATW)
                new_device_names = []
                for building in coordinator.data.buildings:
                    for unit in building.air_to_air_units:
                        if unit.id in new_device_ids:
                            new_device_names.append(f"{unit.name} (ATA)")
                    for unit in building.air_to_water_units:
                        if unit.id in new_device_ids:
                            new_device_names.append(f"{unit.name} (ATW)")

                _LOGGER.info(
                    "Discovered %d new device(s): %s",
                    len(new_device_ids),
                    new_device_names,
                )

                # The helper, not the persistent_notification.create action: it
                # needs no loaded service, so it cannot raise inside the
                # unawaited reload task below and leave an unretrieved exception.
                persistent_notification.async_create(
                    hass,
                    f"New device(s) discovered: {', '.join(new_device_names)}. "
                    "The integration will reload to add them.",
                    title="MELCloud Home",
                    notification_id=f"melcloudhome_new_devices_{entry.entry_id}",
                )

                async def _reload() -> None:
                    """Reload the integration if the entry is still loaded."""
                    if entry.state == ConfigEntryState.LOADED:
                        await hass.config_entries.async_reload(entry.entry_id)

                # Update known devices before reload (prevents infinite loop)
                known_ids.update(new_device_ids)

                hass.async_create_task(_reload())

            # Handle removed devices (log only, no reload)
            removed_device_ids = known_ids - current_ids
            if removed_device_ids:
                _LOGGER.warning(
                    "Device(s) no longer found in MELCloud account: %s",
                    removed_device_ids,
                )
                known_ids.difference_update(removed_device_ids)

        except Exception:
            _LOGGER.exception("Error in device discovery listener")

    return _device_discovery_listener


def _create_unit_devices(
    hass: HomeAssistant,
    entry: ConfigEntry,
    coordinator: MELCloudHomeCoordinator,
) -> None:
    """Create each unit's device before platform setup, naming new ones (ADR-030).

    HA builds an entity's ID from its device's name when the entity first
    registers, so a new device must be named before the platforms run. The
    name is the unit's, written once at creation: a later name write would
    clear the labels users saved on its entities (compat_name, HA 2026.11).
    Existing devices only get the other fields, e.g. the serial number.
    Loops per unit, so the account's service device is never touched.
    """
    from homeassistant.helpers import device_registry as dr

    from .const import DOMAIN
    from .helpers import device_fields

    device_reg = dr.async_get(hass)
    known = {
        identifier
        for device in dr.async_entries_for_config_entry(device_reg, entry.entry_id)
        for identifier in device.identifiers
    }
    for building in coordinator.data.buildings:
        for unit in [*building.air_to_air_units, *building.air_to_water_units]:
            name = {} if (DOMAIN, unit.id) in known else {"name": unit.name}
            device_reg.async_get_or_create(
                config_entry_id=entry.entry_id, **device_fields(unit), **name
            )


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate config entry to new version."""
    if entry.version == 1:
        _LOGGER.info("Migrating config entry from v1 to v2 (adding token storage)")
        new_data = {**entry.data}
        new_data.setdefault("access_token", None)
        new_data.setdefault("refresh_token", None)
        new_data.setdefault("token_expiry", 0.0)
        hass.config_entries.async_update_entry(entry, data=new_data, version=2)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up MELCloud Home from a config entry."""
    # Lazy imports - see module docstring for explanation
    from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, Platform
    from homeassistant.exceptions import ConfigEntryNotReady

    from .const import CONF_DEBUG_MODE, DOMAIN
    from .coordinator import MELCloudHomeCoordinator

    email = entry.data[CONF_EMAIL]
    password = entry.data[CONF_PASSWORD]
    debug_mode = entry.data.get(CONF_DEBUG_MODE, False)

    platforms: list[Platform] = [
        Platform.BINARY_SENSOR,
        Platform.CLIMATE,
        Platform.FAN,
        Platform.SENSOR,
        Platform.SWITCH,
        Platform.WATER_HEATER,
    ]

    # Create API client and coordinator
    # Note: Coordinator will handle authentication on first refresh
    client = MELCloudHomeClient(debug_mode=debug_mode)

    # Restore tokens from config entry (survives HA restarts)
    client.restore_tokens(
        access_token=entry.data.get("access_token"),
        refresh_token=entry.data.get("refresh_token"),
        token_expiry=entry.data.get("token_expiry", 0.0),
    )

    coordinator = MELCloudHomeCoordinator(hass, client, email, password, entry)

    # Fetch initial data (coordinator handles login automatically)
    try:
        await coordinator.async_config_entry_first_refresh()
    except Exception as err:
        await client.close()
        if isinstance(err, ConfigEntryNotReady) and not str(err):
            # Older HA versions leave the message blank for a plain timeout
            raise ConfigEntryNotReady(type(err.__cause__).__name__) from err
        # HA's own error carries the cause and any retry delay
        raise

    # Set up energy polling
    await coordinator.async_setup()

    # Initialize known device IDs from first fetch (both ATA and ATW)
    known_device_ids: set[str] = set()
    for building in coordinator.data.buildings:
        for unit in building.air_to_air_units:
            known_device_ids.add(unit.id)
        for unit in building.air_to_water_units:
            known_device_ids.add(unit.id)

    _LOGGER.info("Initial device discovery: %d device(s) found", len(known_device_ids))

    # Store coordinator and known device IDs
    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN][entry.entry_id] = {
        "coordinator": coordinator,
        "known_device_ids": known_device_ids,
    }

    # Register force refresh service (domain-level, refreshes all coordinators)
    # Note: Handler defined inside function to match lazy import pattern
    # The has_service check prevents re-registration, so only first handler is used
    from homeassistant.core import ServiceCall

    async def handle_force_refresh(_call: ServiceCall) -> None:
        """Handle force refresh service call."""
        # A snapshot: a refresh can find a new unit and reload its entry, which
        # changes hass.data[DOMAIN], or removes it with the last entry, while
        # this loop is suspended.
        entries = list(hass.data.get(DOMAIN, {}).values())
        for entry_data in entries:
            if isinstance(entry_data, dict) and "coordinator" in entry_data:
                await entry_data["coordinator"].async_refresh()
        _LOGGER.debug("Forced refresh for %s coordinator(s)", len(entries))

    # Register service if not already registered
    if not hass.services.has_service(DOMAIN, "force_refresh"):
        hass.services.async_register(
            DOMAIN,
            "force_refresh",
            handle_force_refresh,
            schema=None,  # No parameters
        )

    # Name new devices before their entities register; a unit that appears
    # later reloads the entry (discovery listener), which runs this again.
    _create_unit_devices(hass, entry, coordinator)

    # Forward setup to platforms
    await hass.config_entries.async_forward_entry_setups(entry, platforms)

    # Set up coordinator listener for new device discovery
    entry.async_on_unload(
        coordinator.async_add_listener(_create_discovery_listener(hass, entry))
    )

    # Options changes (e.g. toggling the real-time WebSocket) reload the entry
    # via OptionsFlowWithReload in config_flow.py — no update listener here, so
    # token-only ``entry.data`` writes never tear the integration down.

    return True


async def async_remove_config_entry_device(
    hass: HomeAssistant, config_entry: ConfigEntry, device_entry: DeviceEntry
) -> bool:
    """Allow HA to remove only an obsolete unit, after explicit user request."""
    from homeassistant.config_entries import ConfigEntryState
    from homeassistant.helpers import device_registry as dr

    from .const import DOMAIN

    # Never remove the account service device or devices shared with another
    # config entry, and do not infer a unit ID from unrelated identifiers.
    # HA 2026.12 gives devices a single config_entry_id and deprecates
    # config_entries. Older supported versions still permit shared devices.
    if (owner_id := getattr(device_entry, "config_entry_id", None)) is None:
        owners = device_entry.config_entries
    else:
        owners = {owner_id}
    if (
        config_entry.state is not ConfigEntryState.LOADED
        or device_entry.entry_type is dr.DeviceEntryType.SERVICE
        or owners != {config_entry.entry_id}
        or len(device_entry.identifiers) != 1
    ):
        return False
    domain, unit_id = next(iter(device_entry.identifiers))
    if domain != DOMAIN or not unit_id or unit_id == config_entry.entry_id:
        return False

    registry = dr.async_get(hass)

    def unit_not_shared() -> bool:
        # On newer HA releases, another account may have its own registry
        # device with the same identifier. Keep those devices untouched too.
        if (get_devices := getattr(registry, "async_get_devices", None)) is not None:
            matches = get_devices(identifiers={(DOMAIN, unit_id)})
            return len(matches) == 1 and matches[0] is device_entry
        return True

    entry_data = hass.data.get(DOMAIN, {}).get(config_entry.entry_id)
    if not entry_data or (coordinator := entry_data.get("coordinator")) is None:
        return False

    def unit_absent_from_coordinator() -> bool:
        # If HA still knows the unit as present, wait for the next successful
        # poll before attempting deletion. A missing snapshot proves nothing.
        context = coordinator.data
        return context is not None and not any(
            unit.id == unit_id
            for building in context.buildings
            for unit in (*building.air_to_air_units, *building.air_to_water_units)
        )

    if not unit_not_shared() or not unit_absent_from_coordinator():
        return False

    # A normal refresh may deliberately return cached data after an outage.
    # Require a fresh, validated account inventory instead; fail closed on
    # errors, without changing availability or issuing any control commands.
    try:
        inventory = await coordinator.async_get_unit_inventory()
    except Exception:
        _LOGGER.warning("Cannot confirm MELCloud inventory; device removal refused")
        return False

    # Setup, unload or another registry operation may have run while awaiting
    # the cloud. Do not approve against the old config entry/device snapshot.
    return (
        unit_id not in inventory
        and config_entry.state is ConfigEntryState.LOADED
        and hass.data.get(DOMAIN, {}).get(config_entry.entry_id) is entry_data
        and registry.async_get(device_entry.id) is device_entry
        and unit_not_shared()
        and unit_absent_from_coordinator()
    )


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    # Lazy imports - see module docstring for explanation
    from homeassistant.const import Platform

    from .const import DOMAIN
    from .coordinator import MELCloudHomeCoordinator

    platforms: list[Platform] = [
        Platform.BINARY_SENSOR,
        Platform.CLIMATE,
        Platform.FAN,
        Platform.SENSOR,
        Platform.SWITCH,
        Platform.WATER_HEATER,
    ]

    # Unload platforms
    if unload_ok := await hass.config_entries.async_unload_platforms(entry, platforms):
        # Close client and clean up
        entry_data = hass.data[DOMAIN].pop(entry.entry_id)
        coordinator: MELCloudHomeCoordinator = entry_data["coordinator"]
        await coordinator.async_shutdown()

        # Unregister service if no entries remain
        if not hass.data[DOMAIN]:
            hass.services.async_remove(DOMAIN, "force_refresh")
            hass.data.pop(DOMAIN)

    return unload_ok  # type: ignore[no-any-return]
