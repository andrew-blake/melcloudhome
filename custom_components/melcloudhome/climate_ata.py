"""Air-to-Air (A/C) climate platform for MELCloud Home integration."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntry

from .api.const_ata import TEMP_MAX_HEAT, TEMP_MIN_COOL_DRY, TEMP_MIN_HEAT
from .api.models import AirToAirUnit, Building
from .climate_helpers import HVACActionDeterminer
from .const_ata import (
    ATA_FAN_SPEEDS,
    ATA_TO_HA_HVAC_MODE,
    ATA_VANE_HORIZONTAL_POSITIONS,
    ATA_VANE_POSITIONS,
    HA_HVAC_MODE_TO_ATA,
    ATAEntityBase,
    normalize_to_api,
)
from .helpers import create_device_info, with_debounced_refresh
from .protocols import CoordinatorProtocol

_LOGGER = logging.getLogger(__name__)


class ATAClimate(ATAEntityBase, ClimateEntity):  # type: ignore[misc]
    """Representation of a MELCloud Home climate device."""

    _attr_has_entity_name = True  # Use device name + entity name pattern
    _attr_translation_key = "melcloudhome"  # For icon translations
    _attr_native_temperature_unit = _attr_temperature_unit = "°C"

    def __init__(
        self,
        coordinator: CoordinatorProtocol,
        unit: AirToAirUnit,
        building: Building,
        entry: ConfigEntry,
    ) -> None:
        """Initialize the climate entity."""
        super().__init__(coordinator)
        self._unit_id = unit.id
        self._building_id = building.id
        self._attr_unique_id = unit.id
        self._entry = entry

        # HA's has-entity-name rule: "The main feature of a device gets the
        # name None, so it takes the name of the device itself."
        self._attr_name = None

        # Device info using shared helper
        self._attr_device_info = create_device_info(unit)

        # HVAC modes
        self._attr_hvac_modes = [
            HVACMode.OFF,
            HVACMode.HEAT,
            HVACMode.COOL,
            HVACMode.AUTO,
            HVACMode.DRY,
            HVACMode.FAN_ONLY,
        ]

        # Fan speeds - build dynamically based on device capability
        if unit.capabilities:
            num_speeds = unit.capabilities.number_of_fan_speeds
            # Slice to include "auto" + first N speeds
            self._attr_fan_modes = ATA_FAN_SPEEDS[: num_speeds + 1]
        else:
            # Fallback to all speeds if capabilities not available
            self._attr_fan_modes = ATA_FAN_SPEEDS

        # Swing modes (vertical vane positions)
        self._attr_swing_modes = ATA_VANE_POSITIONS

        # HVAC action determiner (extracted for testability)
        self._action_determiner = HVACActionDeterminer()

    @property
    def hvac_mode(self) -> HVACMode:
        """Return current HVAC mode."""
        device = self.get_device()
        if device is None or not device.power:
            return HVACMode.OFF

        return ATA_TO_HA_HVAC_MODE.get(device.operation_mode, HVACMode.AUTO)

    @property
    def hvac_action(self) -> HVACAction | None:
        """Return the current HVAC action (what device is actually doing).

        This is inferred from the operation mode and temperature difference;
        see HVACActionDeterminer.

        Note: This is polling-based with 60s updates, so may not reflect
        real-time device behavior.
        """
        device = self.get_device()
        if device is None:
            return None
        return self._action_determiner.determine_action(device)

    @property
    def native_current_temperature(self) -> float | None:
        """Return the current temperature."""
        device = self.get_device()
        return device.room_temperature if device else None

    current_temperature = native_current_temperature  # ponytail: pre-2026.11 HA reads this; drop when hacs.json floor >= 2026.11

    @property
    def target_temperature_step(self) -> float:
        """Return temperature step based on device capability.

        Respects hasHalfDegreeIncrements to avoid breaking MELCloud web UI.
        Even though API accepts 0.5°C values, MELCloud UI cannot display them
        properly when hasHalfDegreeIncrements=false.
        """
        device = self.get_device()
        if device and device.capabilities:
            return 0.5 if device.capabilities.has_half_degree_increments else 1.0
        return 1.0  # Safe default

    @property
    def native_target_temperature(self) -> float | None:
        """Return the target temperature."""
        device = self.get_device()
        return device.set_temperature if device else None

    target_temperature = native_target_temperature  # ponytail: pre-2026.11 HA reads this; drop when hacs.json floor >= 2026.11

    @property
    def fan_mode(self) -> str | None:
        """Return the current fan mode (normalized to lowercase)."""
        device = self.get_device()
        if device is None or device.set_fan_speed is None:
            return None
        # Normalize API capitalized value to lowercase for HA
        return device.set_fan_speed.lower()

    @property
    def swing_mode(self) -> str | None:
        """Return the current swing mode (normalized to lowercase)."""
        device = self.get_device()
        if device is None or device.vane_vertical_direction is None:
            return None
        # Normalize API capitalized value to lowercase for HA
        return device.vane_vertical_direction.lower()

    @property
    def swing_horizontal_modes(self) -> list[str]:
        """Return the list of available horizontal swing modes."""
        return ATA_VANE_HORIZONTAL_POSITIONS

    @property
    def swing_horizontal_mode(self) -> str | None:
        """Return the current horizontal swing mode (normalized to lowercase)."""
        device = self.get_device()
        if device is None or device.vane_horizontal_direction is None:
            return None
        # Normalize API capitalized value to lowercase for HA
        return device.vane_horizontal_direction.lower()

    def _temp_limits(self) -> tuple[float, float]:
        """Return (min, max) for the current mode, from the unit's capabilities.

        The API reports separate limits per mode and per unit (ducted units
        differ from wall-mounted ones), and ignores an out-of-range write
        while still answering 200. Falls back to the wall-mounted defaults
        when the unit reports no capabilities.
        """
        device = self.get_device()
        caps = device.capabilities if device else None
        mode = self.hvac_mode
        if caps is None:
            if mode == HVACMode.HEAT:
                return TEMP_MIN_HEAT, TEMP_MAX_HEAT
            return TEMP_MIN_COOL_DRY, TEMP_MAX_HEAT
        if mode == HVACMode.HEAT:
            return caps.min_temp_heat, caps.max_temp_heat
        if mode == HVACMode.AUTO:
            return caps.min_temp_automatic, caps.max_temp_automatic
        return caps.min_temp_cool_dry, caps.max_temp_cool_dry

    @property
    def min_temp(self) -> float:
        """Return the minimum temperature for the current mode."""
        return self._temp_limits()[0]

    @property
    def max_temp(self) -> float:
        """Return the maximum temperature for the current mode."""
        return self._temp_limits()[1]

    @property
    def supported_features(self) -> ClimateEntityFeature:
        """Return the list of supported features."""
        features = (
            ClimateEntityFeature.TARGET_TEMPERATURE
            | ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
        )

        device = self.get_device()
        if device is None:
            return features

        # Check capabilities from device
        if device.capabilities:
            if (
                device.capabilities.has_automatic_fan_speed
                or device.capabilities.number_of_fan_speeds > 0
            ):
                features |= ClimateEntityFeature.FAN_MODE
            if device.capabilities.has_swing or device.capabilities.has_air_direction:
                features |= ClimateEntityFeature.SWING_MODE
                features |= ClimateEntityFeature.SWING_HORIZONTAL_MODE

        return features

    @with_debounced_refresh()
    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Set new HVAC mode."""
        if hvac_mode == HVACMode.OFF:
            await self.coordinator.async_set_power(self._unit_id, False)
        else:
            melcloud_mode = HA_HVAC_MODE_TO_ATA[hvac_mode]
            await self.coordinator.async_set_power_and_mode(
                self._unit_id, True, melcloud_mode
            )

    @with_debounced_refresh()
    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Set the target temperature, and the mode if one was given.

        The service schema accepts an optional mode and Home Assistant forwards
        it without acting on it, so discarding it here carries out half of what
        was asked for, silently.

        The two writes are issued together: awaiting the first would let it
        finish before the second began, and they would go out as a pair the
        device can drop half of (ADR-026). Arriving in one turn, they share a
        single request.
        """
        temperature = kwargs.get("temperature")
        if temperature is None:
            return

        hvac_mode = kwargs.get("hvac_mode")
        if hvac_mode is None:
            await self.coordinator.async_set_temperature(self._unit_id, temperature)
            return

        # Home Assistant validates hvac_mode for set_hvac_mode and not for this
        # service, so an unsupported mode arrives here intact.
        self._valid_mode_or_raise("hvac", hvac_mode, self.hvac_modes)

        await asyncio.gather(
            self.async_set_hvac_mode(HVACMode(hvac_mode)),
            self.coordinator.async_set_temperature(self._unit_id, temperature),
        )

    @with_debounced_refresh()
    async def async_set_fan_mode(self, fan_mode: str) -> None:
        """Set new fan mode."""
        if fan_mode not in self.fan_modes:
            _LOGGER.warning("Invalid fan mode: %s", fan_mode)
            return

        # Convert HA lowercase value back to API capitalized value
        api_value = normalize_to_api(fan_mode)
        await self.coordinator.async_set_fan_speed(self._unit_id, api_value)

    @with_debounced_refresh()
    async def async_set_swing_mode(self, swing_mode: str) -> None:
        """Set new swing mode (vertical vane position)."""
        if swing_mode not in self.swing_modes:
            _LOGGER.warning("Invalid swing mode: %s", swing_mode)
            return

        api_swing = normalize_to_api(swing_mode)
        await self.coordinator.async_set_vane_vertical(self._unit_id, api_swing)

    @with_debounced_refresh()
    async def async_set_swing_horizontal_mode(self, swing_horizontal_mode: str) -> None:
        """Set new horizontal swing mode (horizontal vane position)."""
        if swing_horizontal_mode not in self.swing_horizontal_modes:
            _LOGGER.warning("Invalid horizontal swing mode: %s", swing_horizontal_mode)
            return

        api_horizontal = normalize_to_api(swing_horizontal_mode)
        await self.coordinator.async_set_vane_horizontal(self._unit_id, api_horizontal)

    @with_debounced_refresh()
    async def async_turn_on(self) -> None:
        """Turn the entity on."""
        device = self.get_device()
        if device and device.operation_mode:
            await self.coordinator.async_set_power_and_mode(
                self._unit_id, True, device.operation_mode
            )
        else:
            await self.coordinator.async_set_power(self._unit_id, True)

    @with_debounced_refresh()
    async def async_turn_off(self) -> None:
        """Turn the entity off."""
        await self.coordinator.async_set_power(self._unit_id, False)
