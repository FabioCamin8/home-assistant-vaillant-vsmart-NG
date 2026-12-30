"""The Vaillant vSMART climate platform."""
from __future__ import annotations

import logging

from homeassistant.components.switch import SwitchEntity, SwitchDeviceClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from vaillant_netatmo_api_ng import (
    ApiException,
    NonOkResponseException,
    RequestUnauthorizedException,
)

from .command_errors import describe_error
from .const import DOMAIN
from .entity import VaillantCoordinator, VaillantDeviceEntity, VaillantProgramEntity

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
        except (ApiException, NonOkResponseException) as ex:
            _LOGGER.error("Unable to activate schedule: %s", describe_error(ex))
            raise HomeAssistantError("Unable to activate schedule") from None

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
        except (ApiException, NonOkResponseException) as ex:
            _LOGGER.error("Unable to enable hot water boost: %s", describe_error(ex))
            raise HomeAssistantError("Unable to enable hot water boost") from None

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
        except (ApiException, NonOkResponseException) as ex:
            _LOGGER.error("Unable to disable hot water boost: %s", describe_error(ex))
            raise HomeAssistantError("Unable to disable hot water boost") from None

        await self.coordinator.async_request_refresh()
