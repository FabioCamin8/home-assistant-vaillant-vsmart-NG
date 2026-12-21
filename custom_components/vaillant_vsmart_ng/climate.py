"""The Vaillant vSMART climate platform."""
from __future__ import annotations

from contextlib import suppress
from datetime import datetime, timedelta, timezone
import logging
from typing import Any

from homeassistant.components.climate import ClimateEntity
from homeassistant.components.climate.const import (
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
    PRESET_AWAY,
    PRESET_BOOST,
    PRESET_NONE,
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
    TemperatureControlMode,
    ThermMode,
    ThermSetpointMode,
)

from .const import DOMAIN
from .entity import VaillantCoordinator, VaillantModuleEntity
from .migo_client import MigoThermostatClient
from .migo_features import (
    MODE_AWAY,
    MODE_FROST_GUARD,
    MODE_HOME,
    MODE_MANUAL,
    MODE_MAX,
    MODE_OFF,
    MODE_SCHEDULE,
    read_default_setpoint_duration,
    read_therm_mode,
)
from .room_setpoint import (
    SETPOINT_MODE_MANUAL,
    SelectedSetpoint,
    select_climate_setpoint,
)

_LOGGER = logging.getLogger(__name__)

DEFAULT_TEMPERATURE_INCREASE = 1
TEMP_MAX = 30.0
DEFAULT_BOOST_DURATION = 60

# MiGo's own "Actions rapides" names. Away and Boost use Home Assistant's
# standard preset values ("away" and "boost").
PRESET_NORMAL = "normal"
PRESET_FROST_GUARD = "frost_guard"
PRESET_DHW_ONLY = "dhw_only"

SUPPORTED_FEATURES = (
    ClimateEntityFeature.TARGET_TEMPERATURE | ClimateEntityFeature.PRESET_MODE
)
MIGO_FEATURES = SUPPORTED_FEATURES | (
    ClimateEntityFeature.TURN_OFF | ClimateEntityFeature.TURN_ON
)
SUPPORTED_HVAC_MODES = [HVACMode.AUTO, HVACMode.HEAT]
MIGO_HVAC_MODES = [HVACMode.AUTO, HVACMode.HEAT, HVACMode.OFF]
SUPPORTED_PRESET_MODES = [PRESET_NONE, PRESET_AWAY]
MIGO_PRESET_MODES = [
    PRESET_NORMAL,
    PRESET_AWAY,
    PRESET_FROST_GUARD,
    PRESET_DHW_ONLY,
    PRESET_BOOST,
]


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
    def _is_migo_client(self) -> bool:
        """Return whether the full MiGo settings/quick-action API is available."""

        return isinstance(
            getattr(self.coordinator.data, "client", None),
            MigoThermostatClient,
        )

    @property
    def supported_features(self) -> int:
        """Return the flag of supported features for the climate."""

        if self._is_migo_client:
            return MIGO_FEATURES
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
    def _migo_room_mode(self) -> str | None:
        """Return the raw room setpoint mode reported by homestatus."""

        room_modes = getattr(self.coordinator.data, "room_modes", None) or {}
        mode = room_modes.get(self._module_id)
        return mode if isinstance(mode, str) and mode else None

    @property
    def _home_therm_mode(self) -> str | None:
        """Return the raw homesdata therm_mode (schedule/away/hg)."""

        return read_therm_mode(self._home_settings)

    @property
    def _home_is_away(self) -> bool:
        """Return whether the home-level Away flag is active."""

        if self._is_migo_client:
            return (
                self._home_therm_mode == MODE_AWAY
                or self._migo_room_mode == MODE_AWAY
            )
        return self._module.setpoint_away.setpoint_activate

    @property
    def _default_duration(self) -> int:
        """Return the app's default manual-setpoint duration in minutes."""

        value = read_default_setpoint_duration(self._home_settings)
        if value is not None:
            return value
        return self._device.setpoint_default_duration

    @staticmethod
    def _end_time(minutes: int) -> int:
        """Return a Unix timestamp minutes from now."""

        return int((datetime.now() + timedelta(minutes=minutes)).timestamp())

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

        if self._is_migo_client and self.hvac_mode == HVACMode.OFF:
            return HVACAction.OFF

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

        if self._is_migo_client:
            return MIGO_HVAC_MODES
        return SUPPORTED_HVAC_MODES

    @property
    def hvac_mode(self) -> HVACMode:
        """Return currently selected HVAC operation mode."""

        room_mode = self._migo_room_mode
        if room_mode is not None:
            if room_mode in (MODE_MANUAL, MODE_MAX):
                return HVACMode.HEAT
            if room_mode in (MODE_FROST_GUARD, MODE_OFF):
                return HVACMode.OFF
            if self._home_therm_mode == MODE_FROST_GUARD:
                return HVACMode.OFF
            return HVACMode.AUTO

        if self._setpoint.mode == SETPOINT_MODE_MANUAL:
            return HVACMode.HEAT

        return HVACMode.AUTO

    @property
    def preset_modes(self) -> list[str]:
        """Return the list of available HVAC preset modes."""

        if self._is_migo_client:
            return MIGO_PRESET_MODES
        return SUPPORTED_PRESET_MODES

    @property
    def preset_mode(self) -> str | None:
        """Return the currently selected HVAC preset mode."""

        room_mode = self._migo_room_mode
        if room_mode is None and not self._is_migo_client:
            if self._module.setpoint_away.setpoint_activate:
                return PRESET_AWAY
            return PRESET_NONE

        if self._home_is_away or room_mode == MODE_AWAY:
            return PRESET_AWAY

        if room_mode == MODE_FROST_GUARD and self._home_therm_mode == MODE_FROST_GUARD:
            return PRESET_FROST_GUARD

        if room_mode == MODE_MANUAL:
            target = self.native_target_temperature
            if target is not None and target >= TEMP_MAX - 0.5:
                return PRESET_BOOST
            return None

        if room_mode == MODE_MAX:
            return PRESET_BOOST

        if self._home_therm_mode == MODE_FROST_GUARD:
            return PRESET_FROST_GUARD

        if room_mode == MODE_FROST_GUARD:
            return PRESET_DHW_ONLY

        return PRESET_NORMAL

    async def _call_migo(self, method: Any, *args: Any, **kwargs: Any) -> None:
        """Call a MiGo client command with consistent error translation."""

        try:
            await method(*args, **kwargs)
        except RequestUnauthorizedException:
            raise
        except ApiException as ex:
            _LOGGER.exception("Unable to execute MiGo command: %s", ex)
            raise HomeAssistantError("Unable to execute MiGo command") from ex

    async def _async_set_dhw_only(self, home_id: str, room_id: str) -> None:
        """Replicate MiGo's "Hot water only" quick action."""

        if not self._home_is_away:
            await self._call_migo(
                self._client.async_set_home_therm_mode,
                home_id,
                MODE_SCHEDULE,
                None,
            )
        await self._call_migo(
            self._client.async_set_temperature_control_mode, home_id, "cooling"
        )
        try:
            await self._call_migo(
                self._client.async_set_room_state,
                home_id,
                room_id,
                MODE_FROST_GUARD,
            )
        except Exception:
            with suppress(Exception):
                await self._client.async_set_temperature_control_mode(
                    home_id, "heating"
                )
            raise

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Select new HVAC operation mode."""

        _LOGGER.debug("Setting HVAC mode to: %s", hvac_mode)

        if not self._is_migo_client:
            await self._async_set_hvac_mode_legacy(hvac_mode)
            return

        home_id = self._home.id
        room_id = self._room.id
        if hvac_mode == HVACMode.HEAT:
            await self._call_migo(
                self._client.async_set_temperature_control_mode, home_id, "heating"
            )
            target = self.native_target_temperature
            if target is None:
                target = 20.0
            await self._call_migo(
                self._client.async_set_room_state,
                home_id,
                room_id,
                MODE_MANUAL,
                target,
                self._end_time(self._default_duration),
            )
        elif hvac_mode == HVACMode.AUTO:
            await self._call_migo(
                self._client.async_set_room_state, home_id, room_id, MODE_HOME
            )
            await self._call_migo(
                self._client.async_set_home_therm_mode,
                home_id,
                MODE_SCHEDULE,
                None,
            )
        elif hvac_mode == HVACMode.OFF:
            await self._async_set_dhw_only(home_id, room_id)
        else:
            return

        await self.coordinator.async_request_refresh()

    async def _async_set_hvac_mode_legacy(self, hvac_mode: HVACMode) -> None:
        """Preserve the upstream vSMART-only HVAC mode writes."""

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
            except ApiException as ex:
                _LOGGER.exception("Unable to set HVAC mode: %s", ex)
                raise HomeAssistantError("Unable to set HVAC mode") from ex
        elif hvac_mode == HVACMode.AUTO:
            try:
                await self._client.async_set_state_for_room(
                    self._home.id,
                    self._room.id,
                    ThermSetpointMode.HOME,
                )
            except RequestUnauthorizedException:
                raise
            except ApiException as ex:
                _LOGGER.exception("Unable to set HVAC mode: %s", ex)
                raise HomeAssistantError("Unable to set HVAC mode") from ex

        await self.coordinator.async_request_refresh()

    async def async_turn_on(self) -> None:
        """Turn the thermostat on (manual heat)."""

        await self.async_set_hvac_mode(HVACMode.HEAT)

    async def async_turn_off(self) -> None:
        """Turn the thermostat off (MiGo DHW-only quick action)."""

        await self.async_set_hvac_mode(HVACMode.OFF)

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """Select new HVAC preset mode."""

        _LOGGER.debug("Setting HVAC preset mode to: %s", preset_mode)

        if not self._is_migo_client:
            await self._async_set_preset_mode_legacy(preset_mode)
            return

        home_id = self._home.id
        room_id = self._room.id

        if preset_mode == PRESET_NORMAL:
            await self._call_migo(
                self._client.async_set_room_state, home_id, room_id, MODE_HOME
            )
            await self._call_migo(
                self._client.async_set_home_therm_mode,
                home_id,
                MODE_SCHEDULE,
                None,
            )
        elif preset_mode == PRESET_BOOST:
            await self._call_migo(
                self._client.async_set_temperature_control_mode, home_id, "heating"
            )
            await self._call_migo(
                self._client.async_set_room_state,
                home_id,
                room_id,
                MODE_MANUAL,
                TEMP_MAX,
                self._end_time(DEFAULT_BOOST_DURATION),
            )
        elif preset_mode == PRESET_DHW_ONLY:
            await self._async_set_dhw_only(home_id, room_id)
        elif preset_mode == PRESET_FROST_GUARD:
            await self._call_migo(
                self._client.async_set_room_state, home_id, room_id, MODE_HOME
            )
            await self._call_migo(
                self._client.async_set_home_therm_mode,
                home_id,
                MODE_FROST_GUARD,
                None,
            )
        elif preset_mode == PRESET_AWAY:
            await self._call_migo(
                self._client.async_set_home_therm_mode,
                home_id,
                MODE_AWAY,
                None,
            )
        else:
            _LOGGER.error("Unknown preset mode: %s", preset_mode)
            return

        await self.coordinator.async_request_refresh()

    async def _async_set_preset_mode_legacy(self, preset_mode: str) -> None:
        """Preserve the upstream vSMART-only preset writes."""

        if preset_mode == PRESET_AWAY:
            try:
                await self._client.async_set_home_data(
                    self._home.id,
                    TemperatureControlMode.HEATING,
                    ThermMode.AWAY,
                )
            except RequestUnauthorizedException:
                raise
            except ApiException as ex:
                _LOGGER.exception("Unable to set HVAC preset: %s", ex)
                raise HomeAssistantError("Unable to set HVAC preset") from ex
        elif preset_mode in (PRESET_NONE, PRESET_NORMAL):
            try:
                await self._client.async_set_home_data(
                    self._home.id,
                    TemperatureControlMode.HEATING,
                    ThermMode.SCHEDULE,
                )
            except RequestUnauthorizedException:
                raise
            except ApiException as ex:
                _LOGGER.exception("Unable to set HVAC preset: %s", ex)
                raise HomeAssistantError("Unable to set HVAC preset") from ex

        await self.coordinator.async_request_refresh()

    async def async_set_temperature(self, **kwargs) -> None:
        """Update target room temperature value."""

        new_temperature = kwargs.get(ATTR_TEMPERATURE)
        if new_temperature is None:
            return

        _LOGGER.debug("Setting target temperature to: %s", new_temperature)

        if self._is_migo_client:
            home_id = self._home.id
            await self._call_migo(
                self._client.async_set_temperature_control_mode, home_id, "heating"
            )
            await self._call_migo(
                self._client.async_set_room_state,
                home_id,
                self._room.id,
                MODE_MANUAL,
                new_temperature,
                self._end_time(self._default_duration),
            )
            await self.coordinator.async_request_refresh()
            return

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
        except ApiException as ex:
            _LOGGER.exception("Unable to set target temperature: %s", ex)
            raise HomeAssistantError("Unable to set target temperature") from ex

        await self.coordinator.async_request_refresh()
