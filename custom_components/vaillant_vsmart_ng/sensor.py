"""The Vaillant vSMART climate platform."""
from __future__ import annotations

from dataclasses import dataclass
import logging

from homeassistant.components.sensor import (
    SensorEntity,
    SensorEntityDescription,
    SensorDeviceClass,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, UnitOfEnergy, UnitOfPressure, UnitOfTime, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from vaillant_netatmo_api_ng import api_number

from .const import DOMAIN, SUPPORTED_ENERGY_MEASUREMENT_TYPES, SUPPORTED_DURATION_MEASUREMENT_TYPES
from .entity import (
    VaillantCoordinator,
    VaillantData,
    VaillantDeviceEntity,
    VaillantMeasurementEntity,
    VaillantModuleEntity,
)
from .migo_features import BOILER_MODES
from .reported_entity import (
    ReportedField,
    ReportedFieldEntity,
    async_add_reported_entities,
    boiler_mode,
    gateway_home_status,
    has_module_record,
    has_room_record,
    is_migo,
    module_field,
    room_number,
    thermostats,
)

_LOGGER: logging.Logger = logging.getLogger(__package__)


def _room_temperature(data: VaillantData, module_id: str) -> float | None:
    """Return the temperature the climate entity shows: homestatus, else legacy."""

    value = data.room_temperatures.get(module_id)
    if value is None and (module := data.modules.get(module_id)) is not None:
        value = api_number(getattr(module.measured, "temperature", None))
    return value


def _signal_strength(value: object) -> int | float | None:
    """Preserve fractional readings and omit the decimal for whole numbers."""
    number = api_number(value)
    return int(number) if number is not None and number.is_integer() else number


def _text(value: object) -> str | None:
    """Return a non-empty string or an integer as text, otherwise None."""

    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    return str(value) or None


def _firmware(data: VaillantData, subject_id: str) -> str | None:
    """Return the firmware revision from homestatus, else from the legacy data."""

    value = _text(data.module_records.get(subject_id, {}).get("firmware_revision"))
    if value is None:
        legacy = data.devices.get(subject_id) or data.modules.get(subject_id)
        # The library reports a missing firmware as 0.
        value = _text(getattr(legacy, "firmware", None) or None)
    return value


@dataclass(frozen=True, kw_only=True)
class ReportedSensorDescription(ReportedField, SensorEntityDescription):
    """A sensor created once its value has been reported."""


# The keys are unique ID suffixes: do not change them.
GATEWAY_SENSORS = (
    ReportedSensorDescription(
        key="water_pressure",
        translation_key="water_pressure",
        entity_category=EntityCategory.DIAGNOSTIC,
        device_class=SensorDeviceClass.PRESSURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPressure.BAR,
        value_fn=module_field("water_pressure", api_number),
        available_fn=has_module_record,
    ),
    # The unit of wifi_strength and rf_strength has not been verified.
    ReportedSensorDescription(
        key="wifi_strength",
        translation_key="wifi_strength",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=module_field("wifi_strength", _signal_strength),
        available_fn=has_module_record,
    ),
    ReportedSensorDescription(
        key="firmware",
        translation_key="gateway_firmware",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=_firmware,
    ),
)
THERMOSTAT_SENSORS = (
    ReportedSensorDescription(
        key="room_temperature",
        translation_key="room_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        value_fn=_room_temperature,
    ),
    ReportedSensorDescription(
        key="room_humidity",
        translation_key="room_humidity",
        device_class=SensorDeviceClass.HUMIDITY,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        value_fn=room_number("humidity"),
        available_fn=has_room_record,
    ),
    ReportedSensorDescription(
        key="heating_power_request",
        translation_key="heating_power_request",
        entity_category=EntityCategory.DIAGNOSTIC,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        value_fn=room_number("heating_power_request"),
        available_fn=has_room_record,
    ),
    ReportedSensorDescription(
        key="battery_state",
        translation_key="battery_state",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=module_field("battery_state", _text),
        available_fn=has_module_record,
    ),
    ReportedSensorDescription(
        key="rf_strength",
        translation_key="rf_strength",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=module_field("rf_strength", _signal_strength),
        available_fn=has_module_record,
    ),
    ReportedSensorDescription(
        key="firmware",
        translation_key="thermostat_firmware",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=_firmware,
    ),
)
MIGO_GATEWAY_SENSORS = (
    ReportedSensorDescription(
        key="boiler_mode",
        translation_key="boiler_mode",
        device_class=SensorDeviceClass.ENUM,
        options=list(BOILER_MODES),
        value_fn=boiler_mode,
        available_fn=lambda data, device_id: gateway_home_status(data, device_id)
        is not None,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_devices: AddEntitiesCallback
):
    """Set up Vaillant vSMART from a config entry."""

    coordinator: VaillantCoordinator = hass.data[DOMAIN][entry.entry_id]

    new_devices = [
        VaillantTemperatureSensor(coordinator, device.id)
        for device in coordinator.data.devices.values()
    ] + [
        VaillantBatterySensor(coordinator, device.id, module.id)
        for device in coordinator.data.devices.values()
        for module in device.modules
    ] + [
        VaillantEnergySensor(
            coordinator, device.id, module.id, measurement_type)
        for device in coordinator.data.devices.values()
        for module in device.modules
        for measurement_type in SUPPORTED_ENERGY_MEASUREMENT_TYPES
    ] + [
        VaillantDurationSensor(
            coordinator, device.id, module.id, measurement_type)
        for device in coordinator.data.devices.values()
        for module in device.modules
        for measurement_type in SUPPORTED_DURATION_MEASUREMENT_TYPES
    ]

    async_add_devices(new_devices)

    gateway_sensors = GATEWAY_SENSORS
    if is_migo(coordinator):
        gateway_sensors += MIGO_GATEWAY_SENSORS
    async_add_reported_entities(
        entry,
        coordinator,
        async_add_devices,
        [
            VaillantGatewayReportedSensor(coordinator, description, device_id)
            for device_id in coordinator.data.devices
            for description in gateway_sensors
        ]
        + [
            VaillantThermostatReportedSensor(
                coordinator, description, device_id, module_id
            )
            for device_id, module_id in thermostats(coordinator.data)
            for description in THERMOSTAT_SENSORS
        ],
    )


class _ReportedSensor(ReportedFieldEntity, SensorEntity):
    """State of a sensor described by a ReportedSensorDescription."""

    @property
    def native_value(self) -> float | str | None:
        """Return the reported value."""

        return self.reported_value


class VaillantGatewayReportedSensor(_ReportedSensor, VaillantDeviceEntity):
    """Reported sensor of a gateway."""


class VaillantThermostatReportedSensor(_ReportedSensor, VaillantModuleEntity):
    """Reported sensor of a thermostat."""


class VaillantTemperatureSensor(VaillantDeviceEntity, SensorEntity):
    """Vaillant vSMART Sensor."""

    @property
    def translation_key(self):
        """Return the translation key to translate the entity's name and states."""

        return "outdoor_temperature"

    @property
    def entity_category(self) -> EntityCategory:
        """Return entity category for this sensor."""

        return EntityCategory.DIAGNOSTIC

    @property
    def device_class(self) -> SensorDeviceClass:
        """Return device class for this sensor."""

        return SensorDeviceClass.TEMPERATURE

    @property
    def state_class(self) -> SensorStateClass:
        """Return state class for this sensor."""

        return SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> float:
        """Return current value of temperature level."""

        return self._device.outdoor_temperature.te

    @property
    def native_unit_of_measurement(self) -> str:
        """Return unit of measurement for the temperature level."""

        return UnitOfTemperature.CELSIUS


class VaillantBatterySensor(VaillantModuleEntity, SensorEntity):
    """Vaillant vSMART Sensor."""

    @property
    def entity_category(self) -> EntityCategory:
        """Return entity category for this sensor."""

        return EntityCategory.DIAGNOSTIC

    @property
    def device_class(self) -> SensorDeviceClass:
        """Return device class for this sensor."""

        return SensorDeviceClass.BATTERY

    @property
    def state_class(self) -> SensorStateClass:
        """Return state class for this sensor."""

        return SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> int:
        """Return current value of battery level."""

        return self._module.battery_percent

    @property
    def native_unit_of_measurement(self) -> str:
        """Return unit of measurement for the battery level."""

        return PERCENTAGE


class VaillantEnergySensor(VaillantMeasurementEntity, SensorEntity):
    """Vaillant vSMART Energy Sensor."""

    @property
    def translation_key(self):
        """Return the translation key to translate the entity's name and states."""

        return self._measurement_type.value

    @property
    def entity_category(self) -> EntityCategory:
        """Return entity category for this sensor."""

        return EntityCategory.DIAGNOSTIC

    @property
    def device_class(self) -> SensorDeviceClass:
        """Return device class for this sensor."""

        return SensorDeviceClass.ENERGY

    @property
    def state_class(self) -> SensorStateClass:
        """Return state class for this sensor."""

        return SensorStateClass.TOTAL_INCREASING

    @property
    def native_value(self) -> float | None:
        """Return current value of energy level."""

        if self._measurement is None or not self._measurement.value:
            return None

        return self._measurement.value[-1]

    @property
    def native_unit_of_measurement(self) -> str:
        """Return unit of measurement for the energy level."""

        return UnitOfEnergy.WATT_HOUR


class VaillantDurationSensor(VaillantMeasurementEntity, SensorEntity):
    """Vaillant vSMART Duration Sensor."""

    @property
    def translation_key(self):
        """Return the translation key to translate the entity's name and states."""

        return self._measurement_type.value

    @property
    def entity_category(self) -> EntityCategory:
        """Return entity category for this sensor."""

        return EntityCategory.DIAGNOSTIC

    @property
    def device_class(self) -> SensorDeviceClass:
        """Return device class for this sensor."""

        return SensorDeviceClass.DURATION

    @property
    def state_class(self) -> SensorStateClass:
        """Return state class for this sensor."""

        return SensorStateClass.TOTAL_INCREASING

    @property
    def native_value(self) -> float | None:
        """Return current value of duration."""

        if self._measurement is None or not self._measurement.value:
            return None

        return self._measurement.value[-1]

    @property
    def native_unit_of_measurement(self) -> str:
        """Return unit of measurement for the duration."""

        return UnitOfTime.SECONDS
