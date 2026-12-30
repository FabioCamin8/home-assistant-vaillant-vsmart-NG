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
from .reported_entity import async_add_reported_settings, homes_with_gateway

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
    async_add_reported_settings(
        entry,
        coordinator,
        async_add_devices,
        lambda data: [
            VaillantAnticipationSwitch(coordinator, device_id, home_id)
            for home_id, device_id in homes_with_gateway(data).items()
        ],
    )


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


class VaillantAnticipationSwitch(VaillantDeviceEntity, SwitchEntity):
    """Heating anticipation of a home, shown on the home's gateway."""

    _attr_translation_key = "anticipation"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_device_class = SwitchDeviceClass.SWITCH

    def __init__(
        self, coordinator: VaillantCoordinator, device_id: str, home_id: str
    ) -> None:
        """Initialize."""

        super().__init__(coordinator, device_id)
        self._home_id = home_id

    @property
    def unique_id(self) -> str:
        """Return a unique ID to use for this entity."""

        return f"{self._home_id}_anticipation"

    @property
    def reported_value(self) -> bool | None:
        """Return the last value that homesdata reported, or None without one."""

        settings = self.coordinator.data.heating_settings.get(self._home_id)
        return None if settings is None else settings.anticipation

    @property
    def available(self) -> bool:
        """Return whether homesdata still lists the home."""

        return super().available and (
            self._home_id in self.coordinator.data.heating_settings
        )

    @property
    def is_on(self) -> bool | None:
        """Return true if anticipation is on, None if it is not reported."""

        return self.reported_value

    async def async_turn_on(self, **kwargs):
        """Turn on heating anticipation."""

        await self._async_set(True)

    async def async_turn_off(self, **kwargs):
        """Turn off heating anticipation."""

        await self._async_set(False)

    async def _async_set(self, value: bool) -> None:
        """Send the value for this home and wait until homesdata reports it."""

        await self.coordinator.async_change_setting(
            "heating anticipation",
            lambda client: client.async_set_heating_anticipation(self._home_id, value),
            lambda: self.reported_value is value,
        )
