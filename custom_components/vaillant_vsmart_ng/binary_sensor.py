"""Binary sensors for boiler problems, reachability and home state."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .entity import (
    VaillantCoordinator,
    VaillantData,
    VaillantDeviceEntity,
    VaillantModuleEntity,
)
from .reported_entity import (
    ReportedField,
    ReportedFieldEntity,
    ValueFn,
    async_add_reported_entities,
    away_mode,
    dhw_schedule,
    gateway_reachable,
    has_module_record,
    has_room_record,
    is_migo,
    module_field,
    thermostats,
)


def _bool(value: object) -> bool | None:
    """Return a boolean API value, or None for any other type."""

    return value if isinstance(value, bool) else None


def _list(value: object) -> list | None:
    """Return a list API value, or None for any other type."""

    return value if isinstance(value, list) else None


_boiler_errors = module_field("boiler_error", _list)


def _boiler_error(code: str | None = None) -> ValueFn:
    """Return whether boiler_error lists the code, or anything if code is None."""

    def value(data: VaillantData, device_id: str) -> bool | None:
        errors = _boiler_errors(data, device_id)
        if errors is None:
            return None
        return bool(errors) if code is None else code in errors

    return value


def _boiler_status(data: VaillantData, module_id: str) -> bool | None:
    """Return the status the climate entity uses: homestatus, else legacy."""

    value = data.boiler_statuses.get(module_id)
    if value is None:
        value = _bool(getattr(data.modules.get(module_id), "boiler_status", None))
    return value


def _thermostat_reachable(data: VaillantData, module_id: str) -> bool | None:
    """Return the thermostat's reachability, else that of its room."""

    value = _bool(data.module_records.get(module_id, {}).get("reachable"))
    if value is None:
        value = _bool(data.room_records.get(module_id, {}).get("reachable"))
    return value


@dataclass(frozen=True, kw_only=True)
class ReportedBinarySensorDescription(ReportedField, BinarySensorEntityDescription):
    """A binary sensor created once its value has been reported."""

    shows_boiler_errors: bool = False


def _boiler_error_description(
    key: str, code: str | None = None
) -> ReportedBinarySensorDescription:
    return ReportedBinarySensorDescription(
        key=key,
        translation_key=key,
        entity_category=EntityCategory.DIAGNOSTIC,
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=_boiler_error(code),
        available_fn=has_module_record,
        shows_boiler_errors=True,
    )


# The keys are unique ID suffixes: do not change them.
GATEWAY_BINARY_SENSORS = (
    _boiler_error_description("boiler_error"),
    _boiler_error_description("maintenance", "maintenance"),
    _boiler_error_description("water_pressure_low", "water_pressure"),
    _boiler_error_description("internal_error", "boiler_error_internal"),
    ReportedBinarySensorDescription(
        key="ebus_error",
        translation_key="ebus_error",
        entity_category=EntityCategory.DIAGNOSTIC,
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=module_field("ebus_error", _bool),
        available_fn=has_module_record,
    ),
    ReportedBinarySensorDescription(
        key="gateway_reachable",
        translation_key="gateway_reachable",
        entity_category=EntityCategory.DIAGNOSTIC,
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        value_fn=gateway_reachable,
        available_fn=lambda data, device_id: has_module_record(data, device_id)
        or gateway_reachable(data, device_id) is not None,
    ),
)
THERMOSTAT_BINARY_SENSORS = (
    ReportedBinarySensorDescription(
        key="boiler_status",
        translation_key="boiler_status",
        device_class=BinarySensorDeviceClass.RUNNING,
        value_fn=_boiler_status,
    ),
    ReportedBinarySensorDescription(
        key="reachable",
        translation_key="reachable",
        entity_category=EntityCategory.DIAGNOSTIC,
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        value_fn=_thermostat_reachable,
        available_fn=lambda data, module_id: has_module_record(data, module_id)
        or has_room_record(data, module_id),
    ),
)
MIGO_GATEWAY_BINARY_SENSORS = (
    ReportedBinarySensorDescription(
        key="away_mode",
        translation_key="away_mode",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=away_mode,
    ),
    ReportedBinarySensorDescription(
        key="dhw_schedule",
        translation_key="dhw_schedule",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=dhw_schedule,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_devices: AddEntitiesCallback
) -> None:
    """Set up the binary sensors whose fields the API reports."""

    coordinator: VaillantCoordinator = hass.data[DOMAIN][entry.entry_id]

    gateway_sensors = GATEWAY_BINARY_SENSORS
    if is_migo(coordinator):
        gateway_sensors += MIGO_GATEWAY_BINARY_SENSORS
    async_add_reported_entities(
        entry,
        coordinator,
        async_add_devices,
        [
            VaillantGatewayBinarySensor(coordinator, description, device_id)
            for device_id in coordinator.data.devices
            for description in gateway_sensors
        ]
        + [
            VaillantThermostatBinarySensor(
                coordinator, description, device_id, module_id
            )
            for device_id, module_id in thermostats(coordinator.data)
            for description in THERMOSTAT_BINARY_SENSORS
        ],
    )


class _ReportedBinarySensor(ReportedFieldEntity, BinarySensorEntity):
    """State of a binary sensor described by a ReportedBinarySensorDescription."""

    entity_description: ReportedBinarySensorDescription

    @property
    def is_on(self) -> bool | None:
        """Return the reported value."""

        return self.reported_value

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the raw boiler error codes on the boiler error sensors."""

        if not self.entity_description.shows_boiler_errors:
            return None
        return {"errors": _boiler_errors(self.coordinator.data, self._subject_id)}


class VaillantGatewayBinarySensor(_ReportedBinarySensor, VaillantDeviceEntity):
    """Reported binary sensor of a gateway."""


class VaillantThermostatBinarySensor(_ReportedBinarySensor, VaillantModuleEntity):
    """Reported binary sensor of a thermostat."""
