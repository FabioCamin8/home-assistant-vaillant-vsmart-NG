"""The Vaillant vSMART climate platform."""
from __future__ import annotations

from collections.abc import Mapping
import logging

from homeassistant.components.number import (
    NumberEntity,
    NumberDeviceClass,
    NumberMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .command_errors import describe_error
from .const import DOMAIN
from vaillant_netatmo_api_ng import (
    ApiException,
    NonOkResponseException,
    RequestUnauthorizedException,
)

from .entity import VaillantCoordinator, VaillantDeviceEntity, VaillantModuleEntity
from .reported_entity import async_add_reported_settings, rooms_with_thermostat

_LOGGER: logging.Logger = logging.getLogger(__package__)

# The range and step of the official vSMART and MiGo apps, in °C.
MAX_TEMPERATURE_OFFSET = 5.0
TEMPERATURE_OFFSET_STEP = 0.1


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_devices: AddEntitiesCallback
):
    """Set up Vaillant vSMART from a config entry."""

    coordinator: VaillantCoordinator = hass.data[DOMAIN][entry.entry_id]

    new_devices = [
        VaillantDeviceNumber(coordinator, device.id)
        for device in coordinator.data.devices.values()
    ]
    async_add_devices(new_devices)
    async_add_reported_settings(
        entry,
        coordinator,
        async_add_devices,
        lambda data: [
            VaillantTemperatureOffsetNumber(coordinator, *thermostat, *room)
            for room, thermostat in rooms_with_thermostat(data).items()
        ],
    )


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

        return self._device.setpoint_default_duration

    @property
    def native_unit_of_measurement(self) -> str:
        """Return unit of measurement for the setpoint duration."""

        return UnitOfTime.MINUTES

    async def async_set_native_value(self, value: float) -> None:
        """Update the current value."""

        try:
            await self._client.async_modify_device_params(
                self._device_id,
                int(value),
            )
        except RequestUnauthorizedException:
            raise
        except (ApiException, NonOkResponseException) as ex:
            _LOGGER.error("Unable to update default setpoint duration: %s", describe_error(ex))
            raise HomeAssistantError(
                "Unable to update default setpoint duration"
            ) from None

        await self.coordinator.async_request_refresh()


class VaillantTemperatureOffsetNumber(VaillantModuleEntity, NumberEntity):
    """Correction of a room's measured temperature, shown on the room's thermostat.

    There is no device class: "temperature" would convert this difference to °F like an
    absolute temperature, and the oldest supported Home Assistant has none for differences.
    """

    _attr_translation_key = "temperature_offset"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_native_min_value = -MAX_TEMPERATURE_OFFSET
    _attr_native_max_value = MAX_TEMPERATURE_OFFSET
    _attr_native_step = TEMPERATURE_OFFSET_STEP
    # Typed in: a slider is easy to move by accident and hard to set to a tenth.
    _attr_mode = NumberMode.BOX

    def __init__(
        self,
        coordinator: VaillantCoordinator,
        device_id: str,
        module_id: str,
        home_id: str,
        room_id: str,
    ) -> None:
        """Initialize."""

        super().__init__(coordinator, device_id, module_id)
        self._home_id = home_id
        self._room_id = room_id

    @property
    def unique_id(self) -> str:
        """Return a unique ID to use for this entity."""

        return f"{self._room_id}_temperature_offset"

    @property
    def _room_offsets(self) -> Mapping[str, float | None]:
        """Return the offsets of the rooms that homesdata lists in this home."""

        settings = self.coordinator.data.heating_settings.get(self._home_id)
        return {} if settings is None else settings.room_offsets

    @property
    def reported_value(self) -> float | None:
        """Return the last value that homesdata reported, or None without one."""

        return self._room_offsets.get(self._room_id)

    @property
    def available(self) -> bool:
        """Return whether homesdata still lists the room."""

        return super().available and self._room_id in self._room_offsets

    @property
    def native_value(self) -> float | None:
        """Return the offset in °C, None if it is not reported."""

        return self.reported_value

    async def async_set_native_value(self, value: float) -> None:
        """Send the offset for this room and wait until homesdata reports it."""

        # Whole tenths, without binary rounding noise or a negative zero.
        offset = round(value, 1) + 0.0

        def is_applied() -> bool:
            reported = self.reported_value
            return (
                reported is not None
                and abs(reported - offset) < TEMPERATURE_OFFSET_STEP / 2
            )

        await self.coordinator.async_change_setting(
            "the room temperature offset",
            lambda client: client.async_set_room_temperature_offset(
                self._home_id, self._room_id, offset
            ),
            is_applied,
        )
