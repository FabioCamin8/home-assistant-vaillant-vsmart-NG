"""The Vaillant vSMART climate platform."""
from __future__ import annotations

import logging
import math

from homeassistant.components.water_heater import (
    WaterHeaterEntity,
    WaterHeaterEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from vaillant_netatmo_api_ng import (
    ApiException,
    RequestUnauthorizedException,
    SystemMode,
)

from .const import (
    DOMAIN,
)
from .entity import VaillantCoordinator, VaillantDeviceEntity
from .migo_client import MigoThermostatClient
from .migo_features import (
    BOILER_MODE_DHW_ONLY,
    BOILER_MODE_FROST_GUARD,
    MODE_AWAY,
    MODE_FROST_GUARD,
    MODE_HOME,
    MODE_SCHEDULE,
)

_LOGGER = logging.getLogger(__name__)

OPERATION_HEATING = "heating"
OPERATION_HOT_WATER_ONLY = "hot_water_only"
OPERATION_STAND_BY = "stand_by"

SUPPORTED_FEATURES = (
    WaterHeaterEntityFeature.TARGET_TEMPERATURE | WaterHeaterEntityFeature.OPERATION_MODE
)
SUPPORTED_WATER_HEATER_MODES = [OPERATION_HEATING,
                                OPERATION_HOT_WATER_ONLY, OPERATION_STAND_BY]


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_devices: AddEntitiesCallback
):
    """Set up Vaillant vSMART from a config entry."""

    coordinator: VaillantCoordinator = hass.data[DOMAIN][entry.entry_id]

    new_devices = [
        VaillantWaterHeater(coordinator, device.id)
        for device in coordinator.data.devices.values()
    ]
    async_add_devices(new_devices)


class VaillantWaterHeater(VaillantDeviceEntity, WaterHeaterEntity):
    """Vaillant vSMART Water Heater."""

    @property
    def name(self) -> str:
        """Return the name of the water heater."""

        return None

    @property
    def translation_key(self) -> str:
        """Return the translation key of the water heater."""

        return "vaillant"

    @property
    def _is_migo_client(self) -> bool:
        """Return whether the MiGo quick-action API is available."""

        return isinstance(self._client, MigoThermostatClient)

    @property
    def supported_features(self) -> int:
        """Return the flag of supported features for the water heater."""

        return SUPPORTED_FEATURES

    @property
    def native_temperature_unit(self) -> str:
        """Return the measurement unit for all temperature values."""

        return UnitOfTemperature.CELSIUS

    @property
    def native_current_temperature(self) -> float:
        """Return the current water temperature.

        The API currently exposes the DHW setpoint here. Keep it available
        rather than returning None until a separate measured value is available.
        """

        value = self._module_config.get("dhw_setpoint_temperature")
        if value is None:
            value = self._device.dhw
        return value

    @property
    def native_target_temperature(self) -> float:
        """Return the targeted water temperature."""

        value = self._module_config.get("dhw_setpoint_temperature")
        if value is None:
            value = self._device.dhw
        return value

    @property
    def min_temp(self) -> float:
        """Return the min supported water temperature."""

        value = self._module_config.get("dhw_temperature_min")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        return self._device.dhw_min

    @property
    def max_temp(self) -> float:
        """Return the max supported water temperature."""

        value = self._module_config.get("dhw_temperature_max")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        return self._device.dhw_max

    @property
    def operation_list(self) -> list[str]:
        """Return the list of available operation modes."""

        return SUPPORTED_WATER_HEATER_MODES

    @property
    def current_operation(self) -> str:
        """Return currently selected operation mode."""

        if self._is_migo_client:
            home = self._optional_home
            if home is None:
                return OPERATION_HEATING
            mode = self.coordinator.data.boiler_modes.get(home.id)
            if mode == BOILER_MODE_FROST_GUARD:
                return OPERATION_STAND_BY
            if mode == BOILER_MODE_DHW_ONLY:
                return OPERATION_HOT_WATER_ONLY
            return OPERATION_HEATING

        if self._device.system_mode == SystemMode.FROSTGUARD:
            return OPERATION_STAND_BY
        elif self._device.system_mode == SystemMode.SUMMER:
            return OPERATION_HOT_WATER_ONLY
        else:
            return OPERATION_HEATING

    async def async_set_operation_mode(self, operation_mode: str) -> None:
        """Select new operation mode."""

        _LOGGER.debug(
            "Setting water heater operation mode to: %s", operation_mode)

        if self._is_migo_client:
            await self._async_set_migo_operation_mode(operation_mode)
            return

        # sethomedata is accepted but does not change the system mode that
        # current_operation reads back, so set the system mode itself.
        system_mode = {
            OPERATION_STAND_BY: SystemMode.FROSTGUARD,
            OPERATION_HOT_WATER_ONLY: SystemMode.SUMMER,
            OPERATION_HEATING: SystemMode.WINTER,
        }.get(operation_mode)
        if system_mode is None:
            return

        # The API does not guarantee the order of modules: never take the first.
        thermostat_ids = {
            module.id
            for module in self._device.modules
            if getattr(module, "type", None) == "NAThermVaillant" and module.id
        }
        if len(thermostat_ids) != 1:
            raise HomeAssistantError(
                "Unable to set water heater operation mode: expected exactly one "
                f"thermostat with an ID on this boiler, found {len(thermostat_ids)}"
            )

        try:
            await self._client.async_set_system_mode(
                self._device_id,
                thermostat_ids.pop(),
                system_mode,
            )
        except RequestUnauthorizedException:
            raise
        except ApiException as ex:
            _LOGGER.exception("Unable to set water heater operation mode: %s", ex)
            raise HomeAssistantError(
                "Unable to set water heater operation mode"
            ) from ex

        await self.coordinator.async_request_refresh()

    async def _async_set_migo_operation_mode(self, operation_mode: str) -> None:
        """Replicate MiGo's home-level quick actions."""

        if operation_mode not in SUPPORTED_WATER_HEATER_MODES:
            return

        home = self._home
        thermostat_ids = {
            module.id
            for module in self._device.modules
            if getattr(module, "type", None) == "NAThermVaillant"
            and module.id
        }
        room_ids = [
            room.id
            for room in home.rooms
            if room.id and thermostat_ids.intersection(room.module_ids)
        ]

        try:
            if operation_mode == OPERATION_HEATING:
                await self._client.async_set_home_therm_mode(
                    home.id, MODE_SCHEDULE, None
                )
                for room_id in room_ids:
                    await self._client.async_set_room_state(
                        home.id, room_id, MODE_HOME
                    )
            elif operation_mode == OPERATION_HOT_WATER_ONLY:
                if self._home_therm_mode != MODE_AWAY:
                    await self._client.async_set_home_therm_mode(
                        home.id, MODE_SCHEDULE, None
                    )
                await self._client.async_set_temperature_control_mode(
                    home.id, "cooling"
                )
                for room_id in room_ids:
                    await self._client.async_set_room_state(
                        home.id, room_id, MODE_FROST_GUARD
                    )
            else:
                await self._client.async_set_home_therm_mode(
                    home.id, MODE_FROST_GUARD, None
                )
                for room_id in room_ids:
                    await self._client.async_set_room_state(
                        home.id, room_id, MODE_HOME
                    )
        except RequestUnauthorizedException:
            raise
        except ApiException as ex:
            _LOGGER.exception("Unable to set water heater operation mode: %s", ex)
            raise HomeAssistantError(
                "Unable to set water heater operation mode"
            ) from ex

        await self.coordinator.async_request_refresh()

    @property
    def _home_therm_mode(self) -> str | None:
        """Return the home therm_mode from raw homesdata."""

        home = self._optional_home
        if home is None:
            return None
        value = self.coordinator.data.home_settings.get(home.id, {}).get(
            "therm_mode"
        )
        return value if isinstance(value, str) else None

    async def async_set_temperature(self, **kwargs) -> None:
        """Update target water temperature value."""

        new_temperature = kwargs.get(ATTR_TEMPERATURE)
        if new_temperature is None:
            return

        _LOGGER.debug("Setting target temperature to: %s", new_temperature)

        try:
            if isinstance(self._client, MigoThermostatClient):
                await self._client.async_set_dhw_temperature(
                    self._home.id,
                    self._device_id,
                    int(math.ceil(new_temperature)),
                )
            else:
                await self._client.async_set_hot_water_temperature(
                    self._device_id,
                    int(math.ceil(new_temperature)),
                )
        except RequestUnauthorizedException:
            raise
        except ApiException as ex:
            _LOGGER.exception("Unable to set water temperature: %s", ex)
            raise HomeAssistantError("Unable to set water temperature") from ex

        await self.coordinator.async_request_refresh()
