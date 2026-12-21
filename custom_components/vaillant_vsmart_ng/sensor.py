"""The Vaillant vSMART climate platform."""
from __future__ import annotations

import logging

from homeassistant.components.sensor import (
    SensorEntity,
    SensorDeviceClass,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, UnitOfEnergy, UnitOfTime, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, SUPPORTED_ENERGY_MEASUREMENT_TYPES, SUPPORTED_DURATION_MEASUREMENT_TYPES
from .entity import (
    VaillantCoordinator,
    VaillantDeviceEntity,
    VaillantMeasurementEntity,
    VaillantModuleEntity,
    VaillantModuleSettingsEntity,
    VaillantSettingsEntity,
)
from .migo_features import (
    BOILER_MODE_DHW_ONLY,
    BOILER_MODE_FROST_GUARD,
    BOILER_MODE_NORMAL,
    HEATING_POWER_REQUEST,
)

_LOGGER: logging.Logger = logging.getLogger(__package__)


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
    ] + [
        VaillantRoomHumiditySensor(coordinator, device.id, module.id)
        for device in coordinator.data.devices.values()
        for module in device.modules
        if getattr(module, "type", None) == "NAThermVaillant"
        and module.id in coordinator.data.room_humidities
    ] + [
        VaillantBatteryStateSensor(coordinator, device.id, module.id)
        for device in coordinator.data.devices.values()
        for module in device.modules
        if getattr(module, "type", None) == "NAThermVaillant"
        and "battery_state" in coordinator.data.module_configs.get(module.id, {})
    ]

    if coordinator.data.module_configs or coordinator.data.home_configs:
        new_devices.extend(
            sensor_class(coordinator, device.id, module.id)
            for sensor_class in (
                VaillantHeatingPowerRequestSensor,
                VaillantRoomTemperatureSensor,
            )
            for device in coordinator.data.devices.values()
            for module in device.modules
            if getattr(module, "type", None) == "NAThermVaillant"
        )
        new_devices.extend(
            VaillantBoilerModeSensor(coordinator, device.id)
            for device in coordinator.data.devices.values()
        )
        new_devices.extend(
            VaillantWaterPressureSensor(coordinator, device.id)
            for device in coordinator.data.devices.values()
        )
        new_devices.extend(
            VaillantWifiSignalSensor(coordinator, device.id)
            for device in coordinator.data.devices.values()
        )
        new_devices.extend(
            VaillantGatewayFirmwareSensor(coordinator, device.id)
            for device in coordinator.data.devices.values()
        )
        new_devices.extend(
            VaillantRfSignalSensor(coordinator, device.id, module.id)
            for device in coordinator.data.devices.values()
            for module in device.modules
            if getattr(module, "type", None) == "NAThermVaillant"
        )
        new_devices.extend(
            VaillantThermostatFirmwareSensor(coordinator, device.id, module.id)
            for device in coordinator.data.devices.values()
            for module in device.modules
            if getattr(module, "type", None) == "NAThermVaillant"
        )

    async_add_devices(new_devices)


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

        value = self._device.outdoor_temperature.te
        if value is None:
            value = self._module_config.get("outdoor_temperature")
        return value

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

        value = self._module_config.get("battery_percent")
        if value is not None:
            return value
        return self._module.battery_percent

    @property
    def native_unit_of_measurement(self) -> str:
        """Return unit of measurement for the battery level."""

        return PERCENTAGE


class VaillantBatteryStateSensor(VaillantModuleSettingsEntity, SensorEntity):
    """Raw battery state reported by the MiGo app (high/medium/low)."""

    _settings_unique_id_suffix = "battery_state"

    @property
    def translation_key(self) -> str:
        """Return the translation key."""

        return "battery_state"

    @property
    def entity_category(self) -> EntityCategory:
        """Return the entity category."""

        return EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> str | None:
        """Return the battery state string."""

        value = self._module_config.get("battery_state")
        return str(value) if value is not None else None


class VaillantHeatingPowerRequestSensor(VaillantModuleSettingsEntity, SensorEntity):
    """Current heating power request reported by the MiGo app (0-100%)."""

    _settings_unique_id_suffix = "heating_power_request"

    @property
    def translation_key(self) -> str:
        """Return the translation key."""

        return HEATING_POWER_REQUEST

    @property
    def entity_category(self) -> EntityCategory:
        """Return the entity category."""

        return EntityCategory.DIAGNOSTIC

    @property
    def state_class(self) -> SensorStateClass:
        """Return the state class."""

        return SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> float | None:
        """Return the current heating power request."""

        return self.coordinator.data.heating_power_requests.get(self._module_id)

    @property
    def native_unit_of_measurement(self) -> str:
        """Return the unit of measurement."""

        return PERCENTAGE


class VaillantRoomTemperatureSensor(VaillantModuleSettingsEntity, SensorEntity):
    """Room temperature as a standalone native HA sensor."""

    _settings_unique_id_suffix = "room_temperature"

    @property
    def translation_key(self) -> str:
        """Return the translation key."""

        return "room_temperature"

    @property
    def device_class(self) -> SensorDeviceClass:
        """Return the device class."""

        return SensorDeviceClass.TEMPERATURE

    @property
    def state_class(self) -> SensorStateClass:
        """Return the state class."""

        return SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> float | None:
        """Return the current room temperature."""

        return self.coordinator.data.room_temperatures.get(
            self._module_id, self._module.measured.temperature
        )

    @property
    def native_unit_of_measurement(self) -> str:
        """Return the unit of measurement."""

        return UnitOfTemperature.CELSIUS


class VaillantRoomHumiditySensor(VaillantModuleSettingsEntity, SensorEntity):
    """Room humidity when the hardware/API reports it."""

    _settings_unique_id_suffix = "room_humidity"

    @property
    def translation_key(self) -> str:
        """Return the translation key."""

        return "room_humidity"

    @property
    def device_class(self) -> SensorDeviceClass:
        """Return the device class."""

        return SensorDeviceClass.HUMIDITY

    @property
    def state_class(self) -> SensorStateClass:
        """Return the state class."""

        return SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> float | None:
        """Return the current room humidity."""

        return self.coordinator.data.room_humidities.get(self._module_id)

    @property
    def native_unit_of_measurement(self) -> str:
        """Return the unit of measurement."""

        return PERCENTAGE


class VaillantBoilerModeSensor(VaillantSettingsEntity, SensorEntity):
    """MiGo boiler quick-action mode (Normal / DHW only / Frost guard)."""

    _settings_unique_id_suffix = "boiler_mode"

    @property
    def translation_key(self) -> str:
        """Return the translation key."""

        return "boiler_mode"

    @property
    def device_class(self) -> SensorDeviceClass:
        """Return the device class."""

        return SensorDeviceClass.ENUM

    @property
    def options(self) -> list[str]:
        """Return the possible boiler modes."""

        return [
            BOILER_MODE_NORMAL,
            BOILER_MODE_DHW_ONLY,
            BOILER_MODE_FROST_GUARD,
        ]

    @property
    def native_value(self) -> str | None:
        """Return the derived boiler mode."""

        home = self._optional_home
        if home is None:
            return None
        return self.coordinator.data.boiler_modes.get(home.id)


class VaillantWaterPressureSensor(VaillantSettingsEntity, SensorEntity):
    """Hydraulic water pressure reported by the gateway."""

    _settings_unique_id_suffix = "water_pressure"

    @property
    def translation_key(self) -> str:
        """Return the translation key."""

        return "water_pressure"

    @property
    def entity_category(self) -> EntityCategory:
        """Return the entity category."""

        return EntityCategory.DIAGNOSTIC

    @property
    def device_class(self) -> SensorDeviceClass:
        """Return the device class."""

        return SensorDeviceClass.PRESSURE

    @property
    def state_class(self) -> SensorStateClass:
        """Return the state class."""

        return SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> float | None:
        """Return the water pressure in bar."""

        value = self._module_config.get("water_pressure")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        return None

    @property
    def native_unit_of_measurement(self) -> str:
        """Return the unit of measurement."""

        return "bar"


class VaillantWifiSignalSensor(VaillantSettingsEntity, SensorEntity):
    """Gateway WiFi signal strength."""

    _settings_unique_id_suffix = "wifi_strength"

    @property
    def translation_key(self) -> str:
        """Return the translation key."""

        return "wifi_strength"

    @property
    def entity_category(self) -> EntityCategory:
        """Return the entity category."""

        return EntityCategory.DIAGNOSTIC

    @property
    def entity_registry_enabled_default(self) -> bool:
        """Keep verbose diagnostics disabled until requested."""

        return False

    @property
    def state_class(self) -> SensorStateClass:
        """Return the state class."""

        return SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> float | None:
        """Return the WiFi signal strength."""

        value = self._module_config.get("wifi_strength")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        return None

    @property
    def native_unit_of_measurement(self) -> str:
        """Return the unit of measurement."""

        return PERCENTAGE


class VaillantRfSignalSensor(VaillantModuleSettingsEntity, SensorEntity):
    """Thermostat RF signal strength."""

    _settings_unique_id_suffix = "rf_strength"

    @property
    def translation_key(self) -> str:
        """Return the translation key."""

        return "rf_strength"

    @property
    def entity_category(self) -> EntityCategory:
        """Return the entity category."""

        return EntityCategory.DIAGNOSTIC

    @property
    def entity_registry_enabled_default(self) -> bool:
        """Keep verbose diagnostics disabled until requested."""

        return False

    @property
    def state_class(self) -> SensorStateClass:
        """Return the state class."""

        return SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> float | None:
        """Return the RF signal strength."""

        value = self._module_config.get("rf_strength")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        return None

    @property
    def native_unit_of_measurement(self) -> str:
        """Return the unit of measurement."""

        return PERCENTAGE


class VaillantGatewayFirmwareSensor(VaillantSettingsEntity, SensorEntity):
    """Gateway firmware revision."""

    _settings_unique_id_suffix = "firmware"

    @property
    def translation_key(self) -> str:
        """Return the translation key."""

        return "gateway_firmware"

    @property
    def entity_category(self) -> EntityCategory:
        """Return the entity category."""

        return EntityCategory.DIAGNOSTIC

    @property
    def entity_registry_enabled_default(self) -> bool:
        """Keep verbose diagnostics disabled until requested."""

        return False

    @property
    def native_value(self) -> str | None:
        """Return the firmware revision."""

        value = self._module_config.get("firmware_revision")
        if value is None:
            value = self._device.firmware
        return str(value) if value is not None else None


class VaillantThermostatFirmwareSensor(VaillantModuleSettingsEntity, SensorEntity):
    """Thermostat firmware revision."""

    _settings_unique_id_suffix = "firmware"

    @property
    def translation_key(self) -> str:
        """Return the translation key."""

        return "thermostat_firmware"

    @property
    def entity_category(self) -> EntityCategory:
        """Return the entity category."""

        return EntityCategory.DIAGNOSTIC

    @property
    def entity_registry_enabled_default(self) -> bool:
        """Keep verbose diagnostics disabled until requested."""

        return False

    @property
    def native_value(self) -> str | None:
        """Return the firmware revision."""

        value = self._module_config.get("firmware_revision")
        if value is None:
            value = self._module.firmware
        return str(value) if value is not None else None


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
