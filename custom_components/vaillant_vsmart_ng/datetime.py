"""MiGo Away return-time datetime entity."""

from __future__ import annotations

from datetime import UTC, datetime
import logging

from homeassistant.components.datetime import DateTimeEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util
from vaillant_netatmo_api_ng import ApiException, RequestUnauthorizedException

from .const import DOMAIN
from .entity import VaillantCoordinator, VaillantSettingsEntity
from .migo_features import MODE_AWAY, read_away_until

_LOGGER: logging.Logger = logging.getLogger(__package__)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_devices: AddEntitiesCallback
) -> None:
    """Set up the MiGo Away return-time entity."""

    coordinator: VaillantCoordinator = hass.data[DOMAIN][entry.entry_id]
    if not (coordinator.data.module_configs or coordinator.data.home_configs):
        return

    async_add_devices(
        VaillantAwayUntilDateTime(coordinator, device.id)
        for device in coordinator.data.devices.values()
    )


class VaillantAwayUntilDateTime(VaillantSettingsEntity, DateTimeEntity):
    """Activate Away with an automatic return date/time."""

    _settings_unique_id_suffix = "away_until"
    _attr_icon = "mdi:home-clock"

    @property
    def translation_key(self) -> str:
        """Return the translation key."""

        return "away_until"

    @property
    def native_value(self) -> datetime | None:
        """Return the active Away return time."""

        endtime = read_away_until(self._home_settings)
        if endtime is None:
            return None
        return datetime.fromtimestamp(endtime, tz=UTC)

    async def async_set_value(self, value: datetime) -> None:
        """Activate Away until the requested time."""

        aware_value = dt_util.as_utc(value)
        if aware_value <= datetime.now(UTC):
            raise ServiceValidationError(
                "The Away return time must be in the future"
            )

        try:
            await self._client.async_set_home_therm_mode(
                self._home.id,
                MODE_AWAY,
                int(aware_value.timestamp()),
            )
        except RequestUnauthorizedException:
            raise
        except ApiException as ex:
            _LOGGER.exception("Unable to set Away return time: %s", ex)
            raise HomeAssistantError("Unable to set Away return time") from ex

        await self.coordinator.async_request_refresh()
