"""The Vaillant vSMART climate platform."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging

from homeassistant.components.climate import ClimateEntity
from homeassistant.components.climate.const import (
    HVACAction,
    HVACMode,
    ClimateEntityFeature,
    PRESET_AWAY,
    PRESET_NONE,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from vaillant_netatmo_api_ng import (
    ApiException,
    NonOkResponseException,
    RequestUnauthorizedException,
    SystemMode,
    ThermSetpointMode,
    TemperatureControlMode,
    ThermMode,
)

from .command_errors import describe_error
from .const import (
    DOMAIN,
)
from .entity import VaillantCoordinator, VaillantModuleEntity
from .room_setpoint import (
    SETPOINT_MODE_MANUAL,
    SelectedSetpoint,
    select_climate_setpoint,
)

_LOGGER = logging.getLogger(__name__)

DEFAULT_TEMPERATURE_INCREASE = 1

SUPPORTED_FEATURES = (
    ClimateEntityFeature.TARGET_TEMPERATURE | ClimateEntityFeature.PRESET_MODE
)
SUPPORTED_HVAC_MODES = [HVACMode.AUTO, HVACMode.HEAT]
SUPPORTED_PRESET_MODES = [PRESET_NONE, PRESET_AWAY]


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_devices: AddEntitiesCallback
):
    """Set up Vaillant vSMART from a config entry."""

    coordinator: VaillantCoordinator = hass.data[DOMAIN][entry.entry_id]

    new_devices = [
        VaillantClimate(coordinator, device.id, module.id)
        for device in coordinator.data.devices.values()
        for module in device.modules
    ]
    async_add_devices(new_devices)


class VaillantClimate(VaillantModuleEntity, ClimateEntity):
    """Vaillant vSMART Climate."""

    @property
    def name(self) -> str:
        """Return the name of the climate."""

        return None

    @property
    def supported_features(self) -> int:
        """Return the flag of supported features for the climate."""

        return SUPPORTED_FEATURES

    @property
    def native_temperature_unit(self) -> str:
        """Return the measurement unit for all temperature values."""

        return UnitOfTemperature.CELSIUS

    @property
    def native_current_temperature(self) -> float:
        """Return the current room temperature."""

        return self.coordinator.data.room_temperatures.get(
            self._module_id, self._module.measured.temperature
        )

    @property
    def _setpoint(self) -> SelectedSetpoint:
        """Return the mode and target to show, from homestatus where usable.

        getthermostatsdata can still report the previous mode and target right
        after a write; homestatus may already report the new ones.
        """

        room_setpoints = getattr(self.coordinator.data, "room_setpoints", None) or {}
        return select_climate_setpoint(
            room_setpoints.get(self._module_id), self._module
        )

    @property
    def native_target_temperature(self) -> float:
        """Return the targeted room temperature."""

        return self._setpoint.temperature

    @property
    def extra_state_attributes(self) -> dict[str, str | None]:
        """Expose the cloud-reported end of the current manual setpoint in UTC."""
        end_time = self._setpoint.end_time
        if type(end_time) is not int or end_time <= 0:
            return {"setpoint_end_time": None}

        try:
            end_time_utc = datetime.fromtimestamp(end_time, timezone.utc).isoformat()
        except (OverflowError, OSError, ValueError):
            end_time_utc = None
        return {"setpoint_end_time": end_time_utc}

    @property
    def hvac_action(self) -> HVACAction:
        """Return the currently running HVAC action."""

        if self._device.system_mode in [SystemMode.FROSTGUARD, SystemMode.SUMMER]:
            return HVACAction.OFF

        boiler_status = self.coordinator.data.boiler_statuses.get(self._module_id)
        if boiler_status is None:
            boiler_status = self._module.boiler_status

        if boiler_status is True:
            return HVACAction.HEATING

        return HVACAction.IDLE

    @property
    def hvac_modes(self) -> list[HVACMode]:
        """Return the list of available HVAC operation modes."""

        return SUPPORTED_HVAC_MODES

    @property
    def hvac_mode(self) -> HVACMode:
        """Return currently selected HVAC operation mode."""

        if self._setpoint.mode == SETPOINT_MODE_MANUAL:
            return HVACMode.HEAT

        return HVACMode.AUTO

    @property
    def preset_modes(self) -> list[str]:
        """Return the list of available HVAC preset modes."""

        return SUPPORTED_PRESET_MODES

    @property
    def preset_mode(self) -> str:
        """Return the currently selected HVAC preset mode."""

        if self._module.setpoint_away.setpoint_activate:
            return PRESET_AWAY

        return PRESET_NONE

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Select new HVAC operation mode."""

        _LOGGER.debug("Setting HVAC mode to: %s", hvac_mode)

        if hvac_mode == HVACMode.HEAT:
            endtime = datetime.now() + timedelta(
                minutes=self._device.setpoint_default_duration
            )
            new_temperature = (
                self._module.measured.temperature + DEFAULT_TEMPERATURE_INCREASE
            )
            try:
                await self._client.async_set_state_for_room(
                    self._home.id,
                    self._room.id,
                    ThermSetpointMode.MANUAL,
                    therm_setpoint_temperature=new_temperature,
                    therm_setpoint_end_time=endtime,
                )
            except RequestUnauthorizedException:
                raise
            except (ApiException, NonOkResponseException) as ex:
                _LOGGER.error("Unable to set HVAC mode: %s", describe_error(ex))
                raise HomeAssistantError("Unable to set HVAC mode") from None
        elif hvac_mode == HVACMode.AUTO:
            try:
                await self._client.async_set_state_for_room(
                    self._home.id,
                    self._room.id,
                    ThermSetpointMode.HOME,
                )
            except RequestUnauthorizedException:
                raise
            except (ApiException, NonOkResponseException) as ex:
                _LOGGER.error("Unable to set HVAC mode: %s", describe_error(ex))
                raise HomeAssistantError("Unable to set HVAC mode") from None

        await self.coordinator.async_request_refresh()

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """Select new HVAC preset mode."""

        _LOGGER.debug("Setting HVAC preset mode to: %s", preset_mode)

        if preset_mode == PRESET_AWAY:
            try:
                await self._client.async_set_home_data(
                    self._home.id,
                    TemperatureControlMode.HEATING,
                    ThermMode.AWAY,
                )
            except RequestUnauthorizedException:
                raise
            except (ApiException, NonOkResponseException) as ex:
                _LOGGER.error("Unable to set HVAC preset: %s", describe_error(ex))
                raise HomeAssistantError("Unable to set HVAC preset") from None
        elif preset_mode == PRESET_NONE:
            try:
                await self._client.async_set_home_data(
                    self._home.id,
                    TemperatureControlMode.HEATING,
                    ThermMode.SCHEDULE,
                )
            except RequestUnauthorizedException:
                raise
            except (ApiException, NonOkResponseException) as ex:
                _LOGGER.error("Unable to set HVAC preset: %s", describe_error(ex))
                raise HomeAssistantError("Unable to set HVAC preset") from None

        await self.coordinator.async_request_refresh()

    async def async_set_temperature(self, **kwargs) -> None:
        """Update target room temperature value."""

        new_temperature = kwargs.get(ATTR_TEMPERATURE)
        if new_temperature is None:
            return

        _LOGGER.debug("Setting target temperature to: %s", new_temperature)

        endtime = datetime.now() + timedelta(
            minutes=self._device.setpoint_default_duration
        )

        try:
            await self._client.async_set_state_for_room(
                self._home.id,
                self._room.id,
                ThermSetpointMode.MANUAL,
                therm_setpoint_temperature=new_temperature,
                therm_setpoint_end_time=endtime,
            )
        except RequestUnauthorizedException:
            raise
        except (ApiException, NonOkResponseException) as ex:
            _LOGGER.error("Unable to set target temperature: %s", describe_error(ex))
            raise HomeAssistantError("Unable to set target temperature") from None

        await self.coordinator.async_request_refresh()
