"""The Vaillant vSMART climate platform."""
from __future__ import annotations

import logging

from homeassistant.components.switch import SwitchEntity, SwitchDeviceClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from vaillant_netatmo_api_ng import ApiException, RequestUnauthorizedException

from .const import DOMAIN
from .entity import (
    VaillantCoordinator,
    VaillantDeviceEntity,
    VaillantProgramEntity,
    VaillantSettingsEntity,
)
from .migo_features import (
    MODE_AWAY,
    MODE_SCHEDULE,
    read_anticipation,
    read_away_mode,
)

_LOGGER: logging.Logger = logging.getLogger(__package__)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_devices: AddEntitiesCallback
):
    """Set up Vaillant vSMART from a config entry."""

    coordinator: VaillantCoordinator = hass.data[DOMAIN][entry.entry_id]

    new_devices = [
        VaillantScheduleSwitch(coordinator, device.id,
                               module.id, program_id=program.id)
        for device in coordinator.data.devices.values()
        for module in device.modules
        for program in module.therm_program_list
    ] + [
        VaillantHwbSwitch(coordinator, device.id)
        for device in coordinator.data.devices.values()
    ]
    if coordinator.data.module_configs or coordinator.data.home_configs:
        new_devices.extend(
            VaillantAnticipationSwitch(coordinator, device.id)
            for device in coordinator.data.devices.values()
        )
        new_devices.extend(
            VaillantDhwAlwaysOnSwitch(coordinator, device.id)
            for device in coordinator.data.devices.values()
        )
        new_devices.extend(
            VaillantAwayModeSwitch(coordinator, device.id)
            for device in coordinator.data.devices.values()
        )
    async_add_devices(new_devices)


class VaillantScheduleSwitch(VaillantProgramEntity, SwitchEntity):
    """Vaillant vSMART Switch."""

    @property
    def name(self) -> str:
        """Return the name of the select."""

        return f"{self._program.name}"

    @property
    def entity_category(self) -> EntityCategory:
        """Return entity category for this switch."""

        return EntityCategory.CONFIG

    @property
    def device_class(self) -> SwitchDeviceClass:
        """Return device class for this switch."""

        return SwitchDeviceClass.SWITCH

    @property
    def is_on(self) -> bool:
        """Return true if the switch is on, false otherwise."""

        return self._program.selected

    async def async_turn_on(self, **kwargs):
        """Turn on the switch."""

        try:
            await self._client.async_switch_schedule(
                self._device_id,
                self._module_id,
                self._program_id,
            )
        except RequestUnauthorizedException:
            raise
        except ApiException as ex:
            _LOGGER.exception("Unable to activate schedule: %s", ex)
            raise HomeAssistantError("Unable to activate schedule") from ex

        await self.coordinator.async_request_refresh()

    async def async_turn_off(self, **kwargs):
        """Turn off the switch."""

        raise HomeAssistantError(
            "An active schedule cannot be switched off; activate another schedule instead."
        )


class VaillantHwbSwitch(VaillantDeviceEntity, SwitchEntity):
    """Vaillant vSMART Switch."""

    @property
    def translation_key(self):
        """Return the translation key to translate the entity's name and states."""

        return "hwb"

    @property
    def entity_category(self) -> EntityCategory:
        """Return entity category for this switch."""

        return EntityCategory.CONFIG

    @property
    def device_class(self) -> SwitchDeviceClass:
        """Return device class for this switch."""

        return SwitchDeviceClass.SWITCH

    @property
    def is_on(self) -> bool:
        """Return true if the switch is on, false otherwise."""

        value = self._module_config.get("dhw_enabled")
        if isinstance(value, bool):
            return value
        return self._device.setpoint_hwb.setpoint_activate

    async def async_turn_on(self, **kwargs):
        """Turn on the switch."""

        try:
            await self._client.async_set_state_for_module(
                self._home.id,
                self._device_id,
                True,
            )
        except RequestUnauthorizedException:
            raise
        except ApiException as ex:
            _LOGGER.exception("Unable to enable hot water boost: %s", ex)
            raise HomeAssistantError("Unable to enable hot water boost") from ex

        await self.coordinator.async_request_refresh()

    async def async_turn_off(self, **kwargs):
        """Turn off the switch."""

        try:
            await self._client.async_set_state_for_module(
                self._home.id,
                self._device_id,
                False,
            )
        except RequestUnauthorizedException:
            raise
        except ApiException as ex:
            _LOGGER.exception("Unable to disable hot water boost: %s", ex)
            raise HomeAssistantError("Unable to disable hot water boost") from ex

        await self.coordinator.async_request_refresh()


class VaillantAnticipationSwitch(VaillantSettingsEntity, SwitchEntity):
    """MiGo heating anticipation toggle."""

    _settings_unique_id_suffix = "anticipation"

    @property
    def translation_key(self) -> str:
        """Return the translation key."""

        return "anticipation"

    @property
    def entity_category(self) -> EntityCategory:
        """Return the entity category."""

        return EntityCategory.CONFIG

    @property
    def device_class(self) -> SwitchDeviceClass:
        """Return the device class."""

        return SwitchDeviceClass.SWITCH

    @property
    def is_on(self) -> bool:
        """Return whether heating anticipation is enabled."""

        return read_anticipation(self._home_settings)

    async def async_turn_on(self, **kwargs) -> None:
        """Enable heating anticipation."""

        try:
            await self._client.async_set_anticipation(self._home.id, True)
        except RequestUnauthorizedException:
            raise
        except ApiException as ex:
            _LOGGER.exception("Unable to enable anticipation: %s", ex)
            raise HomeAssistantError("Unable to enable anticipation") from ex

        await self.coordinator.async_request_refresh()

    async def async_turn_off(self, **kwargs) -> None:
        """Disable heating anticipation."""

        try:
            await self._client.async_set_anticipation(self._home.id, False)
        except RequestUnauthorizedException:
            raise
        except ApiException as ex:
            _LOGGER.exception("Unable to disable anticipation: %s", ex)
            raise HomeAssistantError("Unable to disable anticipation") from ex

        await self.coordinator.async_request_refresh()


class VaillantDhwAlwaysOnSwitch(VaillantSettingsEntity, SwitchEntity):
    """MiGo "DHW always on" toggle."""

    _settings_unique_id_suffix = "dhw_always_on"

    @property
    def translation_key(self) -> str:
        """Return the translation key."""

        return "dhw_always_on"

    @property
    def entity_category(self) -> EntityCategory:
        """Return the entity category."""

        return EntityCategory.CONFIG

    @property
    def device_class(self) -> SwitchDeviceClass:
        """Return the device class."""

        return SwitchDeviceClass.SWITCH

    @property
    def is_on(self) -> bool:
        """Return whether DHW is forced always on."""

        return bool(self._module_config.get("dhw_always_on"))

    async def async_turn_on(self, **kwargs) -> None:
        """Force DHW production always on."""

        try:
            await self._client.async_set_dhw_always_on(
                self._home.id, self._device_id, True
            )
        except RequestUnauthorizedException:
            raise
        except ApiException as ex:
            _LOGGER.exception("Unable to enable DHW always-on: %s", ex)
            raise HomeAssistantError("Unable to enable DHW always-on") from ex

        await self.coordinator.async_request_refresh()

    async def async_turn_off(self, **kwargs) -> None:
        """Stop forcing DHW production always on."""

        try:
            await self._client.async_set_dhw_always_on(
                self._home.id, self._device_id, False
            )
        except RequestUnauthorizedException:
            raise
        except ApiException as ex:
            _LOGGER.exception("Unable to disable DHW always-on: %s", ex)
            raise HomeAssistantError("Unable to disable DHW always-on") from ex

        await self.coordinator.async_request_refresh()


class VaillantAwayModeSwitch(VaillantSettingsEntity, SwitchEntity):
    """MiGo home-wide Away switch."""

    _settings_unique_id_suffix = "away_mode"

    @property
    def translation_key(self) -> str:
        """Return the translation key."""

        return "away_mode"

    @property
    def device_class(self) -> SwitchDeviceClass:
        """Return the device class."""

        return SwitchDeviceClass.SWITCH

    @property
    def is_on(self) -> bool:
        """Return whether Away mode is active."""

        return read_away_mode(self._home_settings)

    async def _async_set_away(self, enabled: bool) -> None:
        """Write the home-level therm_mode."""

        try:
            await self._client.async_set_home_therm_mode(
                self._home.id,
                MODE_AWAY if enabled else MODE_SCHEDULE,
                None,
            )
        except RequestUnauthorizedException:
            raise
        except ApiException as ex:
            _LOGGER.exception("Unable to set Away mode: %s", ex)
            raise HomeAssistantError("Unable to set Away mode") from ex

        await self.coordinator.async_request_refresh()

    async def async_turn_on(self, **kwargs) -> None:
        """Enable Away mode."""

        await self._async_set_away(True)

    async def async_turn_off(self, **kwargs) -> None:
        """Disable Away mode."""

        await self._async_set_away(False)
