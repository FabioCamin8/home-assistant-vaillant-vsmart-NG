"""Binary sensors for MiGo diagnostics and quick-action state."""

from __future__ import annotations

import logging

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .entity import (
    VaillantCoordinator,
    VaillantModuleSettingsEntity,
    VaillantSettingsEntity,
)
from .home_targeting import target_room
from .migo_features import read_away_mode
from .migo_schedule import (
    current_week_minutes,
    get_event_schedule,
    zone_dhw_enabled,
)

_LOGGER: logging.Logger = logging.getLogger(__package__)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_devices: AddEntitiesCallback
) -> None:
    """Set up MiGo binary sensors."""

    coordinator: VaillantCoordinator = hass.data[DOMAIN][entry.entry_id]
    if not (coordinator.data.module_configs or coordinator.data.home_configs):
        return

    new_devices = []
    for device in coordinator.data.devices.values():
        new_devices.extend(
            [
                VaillantBoilerErrorBinarySensor(coordinator, device.id),
                VaillantEbusErrorBinarySensor(coordinator, device.id),
                VaillantMaintenanceBinarySensor(coordinator, device.id),
                VaillantWaterPressureLowBinarySensor(coordinator, device.id),
                VaillantInternalErrorBinarySensor(coordinator, device.id),
                VaillantAwayModeBinarySensor(coordinator, device.id),
                VaillantDhwScheduleBinarySensor(coordinator, device.id),
                VaillantGatewayReachableBinarySensor(coordinator, device.id),
            ]
        )
        for module in device.modules:
            if getattr(module, "type", None) != "NAThermVaillant":
                continue
            new_devices.extend(
                [
                    VaillantBoilerStatusBinarySensor(
                        coordinator, device.id, module.id
                    ),
                    VaillantReachableBinarySensor(
                        coordinator, device.id, module.id
                    ),
                ]
            )
    async_add_devices(new_devices)


class _BoilerErrorBase(VaillantSettingsEntity, BinarySensorEntity):
    """Base for binary sensors derived from the gateway boiler_error list."""

    error_key: str | None = None

    @property
    def entity_category(self) -> EntityCategory:
        """Return the entity category."""

        return EntityCategory.DIAGNOSTIC

    @property
    def device_class(self) -> BinarySensorDeviceClass:
        """Return the device class."""

        return BinarySensorDeviceClass.PROBLEM

    @property
    def _boiler_errors(self) -> list | None:
        """Return the raw boiler_error list, or None when not reported."""

        if "boiler_error" not in self._module_config:
            return None
        value = self._module_config.get("boiler_error")
        return value if isinstance(value, list) else []

    @property
    def is_on(self) -> bool | None:
        """Return whether the relevant problem is present."""

        errors = self._boiler_errors
        if errors is None:
            return None
        if self.error_key is None:
            return bool(errors)
        return self.error_key in errors

    @property
    def extra_state_attributes(self) -> dict[str, list]:
        """Expose the raw error identifiers for automations/diagnostics."""

        return {"errors": self._boiler_errors or []}


class VaillantBoilerErrorBinarySensor(_BoilerErrorBase):
    """Any boiler error."""

    _settings_unique_id_suffix = "boiler_error"
    error_key = None

    @property
    def translation_key(self) -> str:
        """Return the translation key."""

        return "boiler_error"


class VaillantEbusErrorBinarySensor(VaillantSettingsEntity, BinarySensorEntity):
    """eBus communication error."""

    _settings_unique_id_suffix = "ebus_error"

    @property
    def translation_key(self) -> str:
        """Return the translation key."""

        return "ebus_error"

    @property
    def entity_category(self) -> EntityCategory:
        """Return the entity category."""

        return EntityCategory.DIAGNOSTIC

    @property
    def device_class(self) -> BinarySensorDeviceClass:
        """Return the device class."""

        return BinarySensorDeviceClass.PROBLEM

    @property
    def is_on(self) -> bool | None:
        """Return the eBus error flag."""

        value = self._module_config.get("ebus_error")
        return value if isinstance(value, bool) else None


class VaillantMaintenanceBinarySensor(_BoilerErrorBase):
    """Maintenance reminder from the boiler_error list."""

    _settings_unique_id_suffix = "maintenance"
    error_key = "maintenance"

    @property
    def translation_key(self) -> str:
        """Return the translation key."""

        return "maintenance"


class VaillantWaterPressureLowBinarySensor(_BoilerErrorBase):
    """Low water pressure alert from the boiler_error list."""

    _settings_unique_id_suffix = "water_pressure_low"
    error_key = "water_pressure"

    @property
    def translation_key(self) -> str:
        """Return the translation key."""

        return "water_pressure_low"


class VaillantInternalErrorBinarySensor(_BoilerErrorBase):
    """Internal boiler error from the boiler_error list."""

    _settings_unique_id_suffix = "internal_error"
    error_key = "boiler_error_internal"

    @property
    def translation_key(self) -> str:
        """Return the translation key."""

        return "internal_error"


class VaillantAwayModeBinarySensor(VaillantSettingsEntity, BinarySensorEntity):
    """Home-level Away flag."""

    _settings_unique_id_suffix = "away_mode"

    @property
    def translation_key(self) -> str:
        """Return the translation key."""

        return "away_mode"

    @property
    def entity_category(self) -> EntityCategory:
        """Return the entity category."""

        return EntityCategory.DIAGNOSTIC

    @property
    def is_on(self) -> bool:
        """Return whether Away is active."""

        return read_away_mode(self._home_settings)


class VaillantGatewayReachableBinarySensor(
    VaillantSettingsEntity, BinarySensorEntity
):
    """Gateway connectivity flag."""

    _settings_unique_id_suffix = "gateway_reachable"

    @property
    def translation_key(self) -> str:
        """Return the translation key."""

        return "gateway_reachable"

    @property
    def entity_category(self) -> EntityCategory:
        """Return the entity category."""

        return EntityCategory.DIAGNOSTIC

    @property
    def device_class(self) -> BinarySensorDeviceClass:
        """Return the device class."""

        return BinarySensorDeviceClass.CONNECTIVITY

    @property
    def is_on(self) -> bool | None:
        """Return whether the gateway is reachable."""

        value = self._module_config.get("reachable")
        return value if isinstance(value, bool) else None


class VaillantDhwScheduleBinarySensor(
    VaillantSettingsEntity, BinarySensorEntity
):
    """Scheduled DHW production for the active timetable slot."""

    _settings_unique_id_suffix = "dhw_schedule"

    @property
    def translation_key(self) -> str:
        """Return the translation key."""

        return "dhw_schedule"

    @property
    def entity_category(self) -> EntityCategory:
        """Return the entity category."""

        return EntityCategory.DIAGNOSTIC

    @property
    def is_on(self) -> bool | None:
        """Return whether the active schedule slot enables DHW production."""

        if read_away_mode(self._home_settings):
            return False
        schedule = get_event_schedule(self._home_settings)
        if schedule is None:
            return None
        return zone_dhw_enabled(
            schedule,
            self._device_id,
            current_week_minutes(dt_util.now()),
        )


class VaillantBoilerStatusBinarySensor(
    VaillantModuleSettingsEntity, BinarySensorEntity
):
    """Thermostat's current boiler running state."""

    _settings_unique_id_suffix = "boiler_status"

    @property
    def translation_key(self) -> str:
        """Return the translation key."""

        return "boiler_status"

    @property
    def device_class(self) -> BinarySensorDeviceClass:
        """Return the device class."""

        return BinarySensorDeviceClass.RUNNING

    @property
    def is_on(self) -> bool | None:
        """Return whether the boiler is heating."""

        value = self.coordinator.data.boiler_statuses.get(self._module_id)
        if value is None:
            value = self._module.boiler_status
        return value if isinstance(value, bool) else None


class VaillantReachableBinarySensor(
    VaillantModuleSettingsEntity, BinarySensorEntity
):
    """Thermostat reachability."""

    _settings_unique_id_suffix = "reachable"

    @property
    def translation_key(self) -> str:
        """Return the translation key."""

        return "reachable"

    @property
    def entity_category(self) -> EntityCategory:
        """Return the entity category."""

        return EntityCategory.DIAGNOSTIC

    @property
    def device_class(self) -> BinarySensorDeviceClass:
        """Return the device class."""

        return BinarySensorDeviceClass.CONNECTIVITY

    @property
    def is_on(self) -> bool | None:
        """Return whether the thermostat is reachable."""

        value = self._module_config.get("reachable")
        if isinstance(value, bool):
            return value

        room = target_room(
            self.coordinator.data.homes.values(), self._module_id
        )
        if room is None:
            return None
        room_status = self.coordinator.data.room_settings.get(room.id, {})
        reachable = room_status.get("reachable")
        return reachable if isinstance(reachable, bool) else None
