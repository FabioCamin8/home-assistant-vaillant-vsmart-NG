"""The Vaillant vSMART climate platform."""
from __future__ import annotations

import logging

from homeassistant.components.number import (
    NumberEntity,
    NumberDeviceClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from vaillant_netatmo_api_ng import ApiException, RequestUnauthorizedException

from .entity import (
    VaillantCoordinator,
    VaillantDeviceEntity,
    VaillantSettingsEntity,
)
from .migo_features import (
    HEATING_CURVE_DEFAULT,
    HEATING_CURVE_MAX,
    HEATING_CURVE_MIN,
    HEATING_CURVE_STEP,
    HYSTERESIS_DEFAULT,
    HYSTERESIS_MAX,
    HYSTERESIS_MIN,
    HYSTERESIS_STEP,
    PID_PERIOD_MAX,
    PID_PERIOD_MIN,
    PID_PERIOD_STEP,
    pid_period_minutes_from_api,
    read_default_setpoint_duration,
    read_heating_algorithm,
    read_heating_curve,
    read_hysteresis,
)

_LOGGER: logging.Logger = logging.getLogger(__package__)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_devices: AddEntitiesCallback
):
    """Set up Vaillant vSMART from a config entry."""

    coordinator: VaillantCoordinator = hass.data[DOMAIN][entry.entry_id]

    new_devices = [
        VaillantDeviceNumber(coordinator, device.id)
        for device in coordinator.data.devices.values()
    ]
    if coordinator.data.module_configs or coordinator.data.home_configs:
        new_devices.extend(
            VaillantHeatingCurveNumber(coordinator, device.id)
            for device in coordinator.data.devices.values()
        )
        new_devices.extend(
            VaillantHysteresisNumber(coordinator, device.id)
            for device in coordinator.data.devices.values()
        )
        new_devices.extend(
            VaillantPidPeriodNumber(coordinator, device.id)
            for device in coordinator.data.devices.values()
        )
        new_devices.extend(
            VaillantDhwSetpointNumber(coordinator, device.id)
            for device in coordinator.data.devices.values()
        )
        for home in coordinator.data.homes.values():
            for room in home.rooms:
                device = next(
                    (
                        candidate
                        for candidate in coordinator.data.devices.values()
                        if any(
                            module.id in room.module_ids
                            for module in candidate.modules
                        )
                    ),
                    None,
                )
                if device is None:
                    continue
                room_settings = coordinator.data.room_settings.get(room.id, {})
                new_devices.append(
                    VaillantRoomTemperatureOffsetNumber(
                        coordinator,
                        device.id,
                        home.id,
                        room.id,
                        room_settings.get("name") or room.id,
                    )
                )
    async_add_devices(new_devices)


class VaillantDeviceNumber(VaillantDeviceEntity, NumberEntity):
    """Vaillant vSMART Number."""

    @property
    def translation_key(self):
        """Return the translation key to translate the entity's name and states."""

        return "default_setpoint_duration"

    @property
    def entity_category(self) -> EntityCategory:
        """Return entity category for this number."""

        return EntityCategory.CONFIG

    @property
    def device_class(self) -> NumberDeviceClass:
        """Return device class for this number."""

        return NumberDeviceClass.DURATION

    @property
    def native_max_value(self) -> float:
        """Return maximal setpoint duration."""

        return 720.0  # 12 hours

    @property
    def native_min_value(self) -> float:
        """Return minimal setpoint duration."""

        return 5.0  # 5 minutes

    @property
    def native_step(self) -> float:
        """Return step for setting setpoint duration."""

        return 5.0  # 5 minutes

    @property
    def native_value(self) -> float:
        """Return current setpoint duration."""

        home_value = None
        if self.coordinator.data.module_configs or self.coordinator.data.home_configs:
            home_value = read_default_setpoint_duration(self._home_settings)
        if home_value is not None:
            return float(home_value)
        return self._device.setpoint_default_duration

    @property
    def native_unit_of_measurement(self) -> str:
        """Return unit of measurement for the setpoint duration."""

        return UnitOfTime.MINUTES

    async def async_set_native_value(self, value: float) -> None:
        """Update the current value."""

        migo_settings_available = bool(
            self.coordinator.data.module_configs or self.coordinator.data.home_configs
        )
        try:
            if (
                migo_settings_available
                and read_default_setpoint_duration(self._home_settings) is not None
            ):
                await self._client.async_set_default_setpoint_duration(
                    self._home.id,
                    int(value),
                )
            else:
                await self._client.async_modify_device_params(
                    self._device_id,
                    int(value),
                )
        except RequestUnauthorizedException:
            raise
        except ApiException as ex:
            _LOGGER.exception("Unable to update default setpoint duration: %s", ex)
            raise HomeAssistantError(
                "Unable to update default setpoint duration"
            ) from ex

        await self.coordinator.async_request_refresh()


class VaillantHeatingCurveNumber(VaillantSettingsEntity, NumberEntity):
    """MiGo heating curve (slope) setting."""

    _settings_unique_id_suffix = "heating_curve"

    @property
    def translation_key(self) -> str:
        """Return the translation key for the heating curve."""

        return "heating_curve"

    @property
    def entity_category(self) -> EntityCategory:
        """Return the entity category."""

        return EntityCategory.CONFIG

    @property
    def native_min_value(self) -> float:
        """Return the minimum heating curve."""

        return HEATING_CURVE_MIN

    @property
    def native_max_value(self) -> float:
        """Return the maximum heating curve."""

        return HEATING_CURVE_MAX

    @property
    def native_step(self) -> float:
        """Return the heating curve step."""

        return HEATING_CURVE_STEP

    @property
    def native_value(self) -> float | None:
        """Return the heating curve reported by the MiGo settings API."""

        if not self._module_config and not self._home_config:
            return None
        value = read_heating_curve(self._module_config)
        # The MiGo settings web app shows 2.6 whenever the value is absent.
        return value if value is not None else HEATING_CURVE_DEFAULT

    @property
    def extra_state_attributes(self) -> dict[str, bool]:
        """Tell whether the cloud actually reported the curve or the UI default is shown."""

        return {
            "reported_by_api": read_heating_curve(self._module_config) is not None
        }

    async def async_set_native_value(self, value: float) -> None:
        """Update the heating curve."""

        try:
            await self._client.async_set_heating_curve(self._device_id, value)
        except RequestUnauthorizedException:
            raise
        except ApiException as ex:
            _LOGGER.exception("Unable to update heating curve: %s", ex)
            raise HomeAssistantError("Unable to update heating curve") from ex

        await self.coordinator.async_request_refresh()


class VaillantHysteresisNumber(VaillantSettingsEntity, NumberEntity):
    """MiGo simple-heating-algorithm hysteresis threshold."""

    _settings_unique_id_suffix = "hysteresis"

    @property
    def translation_key(self) -> str:
        """Return the translation key for hysteresis."""

        return "hysteresis"

    @property
    def entity_category(self) -> EntityCategory:
        """Return the entity category."""

        return EntityCategory.CONFIG

    @property
    def native_min_value(self) -> float:
        """Return the minimum hysteresis."""

        return HYSTERESIS_MIN

    @property
    def native_max_value(self) -> float:
        """Return the maximum hysteresis."""

        return HYSTERESIS_MAX

    @property
    def native_step(self) -> float:
        """Return the hysteresis step."""

        return HYSTERESIS_STEP

    @property
    def native_unit_of_measurement(self) -> str:
        """Return the unit of measurement."""

        return "°C"

    @property
    def native_value(self) -> float | None:
        """Return the hysteresis threshold reported by the API."""

        if not self._module_config:
            return None
        value = read_hysteresis(self._module_config)
        return value if value is not None else HYSTERESIS_DEFAULT

    @property
    def available(self) -> bool:
        """Hysteresis is only used by the simple heating algorithm."""

        return (
            super().available
            and read_heating_algorithm(self._module_config) != "pid_algo"
        )

    async def async_set_native_value(self, value: float) -> None:
        """Update the hysteresis threshold."""

        try:
            await self._client.async_set_hysteresis(self._device_id, value)
        except RequestUnauthorizedException:
            raise
        except ApiException as ex:
            _LOGGER.exception("Unable to update hysteresis: %s", ex)
            raise HomeAssistantError("Unable to update hysteresis") from ex

        await self.coordinator.async_request_refresh()


class VaillantPidPeriodNumber(VaillantSettingsEntity, NumberEntity):
    """MiGo PID minimum heating time."""

    _settings_unique_id_suffix = "pid_period"

    @property
    def translation_key(self) -> str:
        """Return the translation key for the PID period."""

        return "pid_period"

    @property
    def entity_category(self) -> EntityCategory:
        """Return the entity category."""

        return EntityCategory.CONFIG

    @property
    def native_min_value(self) -> float:
        """Return the minimum PID period in minutes."""

        return float(PID_PERIOD_MIN)

    @property
    def native_max_value(self) -> float:
        """Return the maximum PID period in minutes."""

        return float(PID_PERIOD_MAX)

    @property
    def native_step(self) -> float:
        """Return the PID period step."""

        return float(PID_PERIOD_STEP)

    @property
    def native_unit_of_measurement(self) -> str:
        """Return the unit of measurement."""

        return UnitOfTime.MINUTES

    @property
    def native_value(self) -> float | None:
        """Return the PID period in minutes."""

        period = pid_period_minutes_from_api(
            self._module_config.get("pid_algo_period")
        )
        return float(period) if period is not None else None

    @property
    def available(self) -> bool:
        """PID minimum time is only used by the PID heating algorithm."""

        return (
            super().available
            and read_heating_algorithm(self._module_config) == "pid_algo"
        )

    async def async_set_native_value(self, value: float) -> None:
        """Update the PID minimum heating time."""

        try:
            await self._client.async_set_pid_period(self._device_id, value)
        except RequestUnauthorizedException:
            raise
        except ApiException as ex:
            _LOGGER.exception("Unable to update PID period: %s", ex)
            raise HomeAssistantError("Unable to update PID period") from ex

        await self.coordinator.async_request_refresh()


class VaillantDhwSetpointNumber(VaillantSettingsEntity, NumberEntity):
    """MiGo domestic hot water setpoint."""

    _settings_unique_id_suffix = "dhw_setpoint"

    @property
    def translation_key(self) -> str:
        """Return the translation key for the DHW setpoint."""

        return "dhw_setpoint"

    @property
    def entity_category(self) -> EntityCategory:
        """Return the entity category."""

        return EntityCategory.CONFIG

    @property
    def device_class(self) -> NumberDeviceClass:
        """Return the device class."""

        return NumberDeviceClass.TEMPERATURE

    @property
    def native_unit_of_measurement(self) -> str:
        """Return the unit of measurement."""

        return "°C"

    @property
    def native_min_value(self) -> float:
        """Return the minimum DHW setpoint."""

        value = self._module_config.get("dhw_temperature_min")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        if self._device.dhw_min is not None:
            return float(self._device.dhw_min)
        return 45.0

    @property
    def native_max_value(self) -> float:
        """Return the maximum DHW setpoint."""

        value = self._module_config.get("dhw_temperature_max")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        if self._device.dhw_max is not None:
            return float(self._device.dhw_max)
        return 65.0

    @property
    def native_step(self) -> float:
        """Return the DHW setpoint step."""

        return 1.0

    @property
    def native_value(self) -> float | None:
        """Return the current DHW setpoint."""

        value = self._module_config.get("dhw_setpoint_temperature")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        if self._device.dhw is not None:
            return float(self._device.dhw)
        return None

    async def async_set_native_value(self, value: float) -> None:
        """Update the DHW setpoint."""

        home = self._home
        try:
            await self._client.async_set_dhw_temperature(
                home.id, self._device_id, int(round(value))
            )
        except RequestUnauthorizedException:
            raise
        except ApiException as ex:
            _LOGGER.exception("Unable to update DHW setpoint: %s", ex)
            raise HomeAssistantError("Unable to update DHW setpoint") from ex

        await self.coordinator.async_request_refresh()


class VaillantRoomTemperatureOffsetNumber(VaillantSettingsEntity, NumberEntity):
    """MiGo per-room measured-temperature offset."""

    _settings_unique_id_suffix = "temperature_offset"

    def __init__(
        self,
        coordinator: VaillantCoordinator,
        device_id: str,
        home_id: str,
        room_id: str,
        room_name: str,
    ) -> None:
        """Initialize the room offset entity."""

        super().__init__(coordinator, device_id)
        self._home_id = home_id
        self._room_id = room_id
        self._room_name = room_name

    @property
    def name(self) -> str:
        """Return a readable name including the room."""

        return f"{self._room_name} temperature offset"

    @property
    def unique_id(self) -> str:
        """Return a stable per-room unique ID."""

        return f"{self._room_id}_temperature_offset"

    @property
    def entity_category(self) -> EntityCategory:
        """Return the entity category."""

        return EntityCategory.CONFIG

    @property
    def device_class(self) -> NumberDeviceClass:
        """Return the device class."""

        return NumberDeviceClass.TEMPERATURE

    @property
    def native_unit_of_measurement(self) -> str:
        """Return the unit of measurement."""

        return "°C"

    @property
    def native_min_value(self) -> float:
        """Return the minimum offset."""

        return -5.0

    @property
    def native_max_value(self) -> float:
        """Return the maximum offset."""

        return 5.0

    @property
    def native_step(self) -> float:
        """Return the offset step."""

        return 0.1

    @property
    def native_value(self) -> float | None:
        """Return the room's temperature offset."""

        settings = self.coordinator.data.room_settings.get(self._room_id, {})
        value = settings.get("measure_offset_NAVaillant_temperature")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        return 0.0

    async def async_set_native_value(self, value: float) -> None:
        """Update the room temperature offset."""

        try:
            await self._client.async_set_room_temperature_offset(
                self._home_id, self._room_id, value
            )
        except RequestUnauthorizedException:
            raise
        except ApiException as ex:
            _LOGGER.exception("Unable to update room temperature offset: %s", ex)
            raise HomeAssistantError(
                "Unable to update room temperature offset"
            ) from ex

        await self.coordinator.async_request_refresh()
