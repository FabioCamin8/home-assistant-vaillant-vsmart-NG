"""The Vaillant vSMART button platform (MiGo settings)."""

from __future__ import annotations

import logging

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from vaillant_netatmo_api_ng import ApiException, RequestUnauthorizedException

from .const import DOMAIN
from .entity import VaillantCoordinator, VaillantSettingsEntity

_LOGGER: logging.Logger = logging.getLogger(__package__)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_devices: AddEntitiesCallback
) -> None:
    """Set up the MiGo reset-heating-curve button."""

    coordinator: VaillantCoordinator = hass.data[DOMAIN][entry.entry_id]
    if not (coordinator.data.module_configs or coordinator.data.home_configs):
        return

    async_add_devices(
        VaillantResetHeatingCurveButton(coordinator, device.id)
        for device in coordinator.data.devices.values()
    )


class VaillantResetHeatingCurveButton(VaillantSettingsEntity, ButtonEntity):
    """Reset the MiGo heating curve to its automatic/default value."""

    _settings_unique_id_suffix = "reset_heating_curve"

    @property
    def translation_key(self) -> str:
        """Return the translation key."""

        return "reset_heating_curve"

    @property
    def entity_category(self) -> EntityCategory:
        """Return the entity category."""

        return EntityCategory.CONFIG

    async def async_press(self) -> None:
        """Reset the heating curve."""

        try:
            await self._client.async_reset_heating_curve(self._device_id)
        except RequestUnauthorizedException:
            raise
        except ApiException as ex:
            _LOGGER.exception("Unable to reset heating curve: %s", ex)
            raise HomeAssistantError("Unable to reset heating curve") from ex

        await self.coordinator.async_request_refresh()
