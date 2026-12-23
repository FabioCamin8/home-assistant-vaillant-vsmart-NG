"""Vaillant vSMART entity classes."""
from datetime import timedelta, datetime
import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
    UpdateFailed,
)
from vaillant_netatmo_api_ng import (
    ApiException,
    Home,
    Room,
    Device,
    Module,
    NonOkResponseException,
    Program,
    ThermostatClient,
    RequestUnauthorizedException,
    MeasurementScale,
    MeasurementItem,
    MeasurementType,
)

from .const import DOMAIN, SUPPORTED_ENERGY_MEASUREMENT_TYPES, SUPPORTED_DURATION_MEASUREMENT_TYPES
from .devices import gateway_device_info, module_device_info
from .room_temperature import resolve_room_temperatures
from .room_setpoint import (
    RoomSetpoint,
    resolve_room_setpoints,
    select_climate_setpoint,
)
from .boiler_status import resolve_boiler_statuses
from .home_targeting import target_home, target_room
from .migo_client import MigoThermostatClient
from .migo_features import derive_boiler_mode, resolve_room_values

UPDATE_INTERVAL = timedelta(minutes=5)

UNKNOWN_PLACEMENT_ERROR = (
    "Cannot tell which Vaillant home and room to send this command to: "
    "the account's homes data must list the thermostat in exactly one room"
)

_LOGGER: logging.Logger = logging.getLogger(__package__)


async def _async_load_migo_settings(
    client: ThermostatClient,
    homes: list[Home],
    room_settings: dict[str, dict],
    module_configs: dict[str, dict] | None = None,
) -> tuple[dict[str, dict], dict[str, dict]]:
    """Fetch MiGo module/home settings, merging both known endpoints.

    The settings web app reads module settings from getconfigs and merges the
    read-only device-state records on top. Both are optional for vSMART.
    """

    module_configs = dict(module_configs or {})
    home_configs: dict[str, dict] = {}

    migo_client = isinstance(client, MigoThermostatClient)
    if migo_client:
        for home in homes:
            if not home.id:
                continue
            try:
                config_body = await client.async_get_home_config(home.id)
            except RequestUnauthorizedException:
                # Let the coordinator start the reauthentication flow.
                raise
            except (ApiException, NonOkResponseException, ValueError) as ex:
                _LOGGER.debug("MiGo getconfigs unavailable (%s)", type(ex).__name__)
                continue
            home_config = config_body.get("home")
            if not isinstance(home_config, dict):
                continue
            home_configs[home.id] = home_config
            for module in home_config.get("modules") or []:
                if isinstance(module, dict) and isinstance(module.get("id"), str):
                    module_configs.setdefault(module["id"], {}).update(module)
            for room in home_config.get("rooms") or []:
                if isinstance(room, dict) and isinstance(room.get("id"), str):
                    room_settings.setdefault(room["id"], {}).update(room)

    if migo_client:
        try:
            readonly_modules = await client.async_get_readonly_device_states()
        except RequestUnauthorizedException:
            # Let the coordinator start the reauthentication flow.
            raise
        except (ApiException, NonOkResponseException, ValueError) as ex:
            _LOGGER.debug(
                "MiGo getreadonlydevicestate unavailable (%s)", type(ex).__name__
            )
        else:
            for module in readonly_modules:
                if isinstance(module, dict) and isinstance(module.get("id"), str):
                    module_configs.setdefault(module["id"], {}).update(module)

    return module_configs, home_configs


async def _async_fetch_home_statuses(
    client: ThermostatClient, homes: list[Home]
) -> tuple[
    dict[str, dict],
    dict[str, dict],
    dict[str, dict[str, float]],
    dict[str, dict[str, dict]],
    dict[str, dict[str, dict]],
]:
    """Fetch optional homestatus data for every MiGo home."""

    statuses_by_home: dict[str, dict] = {}
    boiler_statuses_by_home: dict[str, dict] = {}
    heating_power_by_home: dict[str, dict[str, float]] = {}
    room_status_by_home: dict[str, dict[str, dict]] = {}
    module_status_by_home: dict[str, dict[str, dict]] = {}

    for home in homes:
        if not home.id or not any(room.module_ids for room in home.rooms):
            continue
        try:
            if isinstance(client, MigoThermostatClient):
                snapshot, heating_power, room_status, module_status = (
                    await client.async_get_home_status_details(home.id)
                )
            else:
                snapshot = await client.async_get_home_status_snapshot(home.id)
                heating_power = {}
                room_status = {}
                module_status = {}
        except (ApiException, ValueError) as ex:
            # Do not log exception bodies; they may include account IDs.
            _LOGGER.warning(
                "Vaillant homestatus unavailable (%s); using legacy temperatures and boiler states",
                type(ex).__name__,
            )
            continue
        statuses_by_home[home.id] = snapshot.rooms
        boiler_statuses_by_home[home.id] = snapshot.boiler_statuses
        heating_power_by_home[home.id] = heating_power
        room_status_by_home[home.id] = room_status
        module_status_by_home[home.id] = module_status

    return (
        statuses_by_home,
        boiler_statuses_by_home,
        heating_power_by_home,
        room_status_by_home,
        module_status_by_home,
    )


def _derive_migo_room_data(
    homes: list[Home],
    devices: list[Device],
    statuses_by_home: dict[str, dict],
    room_status_by_home: dict[str, dict[str, dict]],
    home_settings: dict[str, dict],
) -> tuple[dict[str, str], dict[str, float], dict[str, str]]:
    """Derive room modes/humidity and per-home boiler quick-action modes."""

    modes_by_home = {
        home_id: {
            room_id: status.setpoint_mode
            for room_id, status in statuses.items()
            if status.setpoint_mode
        }
        for home_id, statuses in statuses_by_home.items()
    }
    room_modes = resolve_room_values(homes, devices, modes_by_home)

    humidities_by_home: dict[str, dict[str, float]] = {}
    for home_id, statuses in room_status_by_home.items():
        humidities: dict[str, float] = {}
        for room_id, status in statuses.items():
            humidity = status.get("humidity")
            if isinstance(humidity, (int, float)) and not isinstance(humidity, bool):
                humidities[room_id] = float(humidity)
        humidities_by_home[home_id] = humidities
    room_humidities = resolve_room_values(homes, devices, humidities_by_home)

    boiler_modes = {
        home.id: derive_boiler_mode(
            home_settings.get(home.id, {}).get("therm_mode"),
            [
                status.setpoint_mode
                for status in statuses_by_home.get(home.id, {}).values()
            ],
        )
        for home in homes
        if home.id
    }
    return room_modes, room_humidities, boiler_modes


class VaillantData:
    """Class holding data which coordinator provides to the entity."""

    def __init__(self, client: ThermostatClient, homes: list[Home], devices: list[Device],
                 measurements: dict[tuple[str, str, MeasurementType], MeasurementItem],
                 room_temperatures: dict[str, float] | None = None,
                 boiler_statuses: dict[str, bool] | None = None,
                 room_setpoints: dict[str, RoomSetpoint] | None = None,
                 heating_power_requests: dict[str, float] | None = None,
                 module_configs: dict[str, dict] | None = None,
                 home_configs: dict[str, dict] | None = None,
                 home_settings: dict[str, dict] | None = None,
                 room_settings: dict[str, dict] | None = None,
                 room_modes: dict[str, str] | None = None,
                 room_humidities: dict[str, float] | None = None,
                 boiler_modes: dict[str, str] | None = None) -> None:
        """Initialize."""

        self.client = client
        self.homes = {home.id: home for home in homes}
        self.devices = {device.id: device for device in devices}
        self.modules = {
            module.id: module for device in devices for module in device.modules
        }
        self.programs = {
            program.id: program
            for device in devices
            for module in device.modules
            for program in module.therm_program_list
        }
        self.measurements = measurements
        # Keyed by thermostat module ID; no dependency on rooms[0] ordering.
        self.room_temperatures = room_temperatures if room_temperatures is not None else {}
        self.boiler_statuses = boiler_statuses if boiler_statuses is not None else {}
        self.room_setpoints = room_setpoints if room_setpoints is not None else {}
        self.heating_power_requests = (
            heating_power_requests if heating_power_requests is not None else {}
        )
        # MiGo/Vaillant settings, keyed by module, home and room IDs.
        self.module_configs = module_configs if module_configs is not None else {}
        self.home_configs = home_configs if home_configs is not None else {}
        self.home_settings = home_settings if home_settings is not None else {}
        self.room_settings = room_settings if room_settings is not None else {}
        # Raw per-room states for MiGo quick actions / diagnostics.
        self.room_modes = room_modes if room_modes is not None else {}
        self.room_humidities = (
            room_humidities if room_humidities is not None else {}
        )
        self.boiler_modes = boiler_modes if boiler_modes is not None else {}


class VaillantCoordinator(DataUpdateCoordinator[VaillantData]):
    """Class to manage fetching data from the API."""

    def __init__(self, hass: HomeAssistant, client: ThermostatClient) -> None:
        """Initialize."""

        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_method=self._update_method,
            update_interval=UPDATE_INTERVAL,
        )

        self._client = client

    async def _update_method(self) -> VaillantData:
        """Fetch data from API endpoint.

        This is the place to pre-process the data to lookup tables
        so entities can quickly look up their data.
        """

        try:
            raw_homes: list[dict] = []
            if isinstance(self._client, MigoThermostatClient):
                homes, raw_homes = await self._client.async_get_homes_data_with_raw()
            else:
                homes = await self._client.async_get_homes_data()
            devices = await self._client.async_get_thermostats_data()

            home_settings = {
                home["id"]: home
                for home in raw_homes
                if isinstance(home, dict) and isinstance(home.get("id"), str)
            }
            room_settings: dict[str, dict] = {}
            for raw_home in home_settings.values():
                for room in raw_home.get("rooms") or []:
                    if isinstance(room, dict) and isinstance(room.get("id"), str):
                        room_settings[room["id"]] = room
            static_module_configs: dict[str, dict] = {}
            for raw_home in home_settings.values():
                for module in raw_home.get("modules") or []:
                    if not isinstance(module, dict):
                        continue
                    module_id = module.get("id") or module.get("_id")
                    if isinstance(module_id, str):
                        static_module_configs[module_id] = dict(module)

            # Homestatus is optional: failure must not affect boiler controls
            # or other entities. Legacy temperatures and boiler states remain fallback.
            (
                statuses_by_home,
                boiler_statuses_by_home,
                heating_power_by_home,
                room_status_by_home,
                module_status_by_home,
            ) = await _async_fetch_home_statuses(self._client, homes)
            room_temperatures = resolve_room_temperatures(
                homes, devices, statuses_by_home
            )
            boiler_statuses = resolve_boiler_statuses(
                homes, devices, statuses_by_home, boiler_statuses_by_home
            )
            room_setpoints = resolve_room_setpoints(homes, devices, statuses_by_home)
            heating_power_requests = resolve_room_values(
                homes, devices, heating_power_by_home
            )
            room_modes, room_humidities, boiler_modes = _derive_migo_room_data(
                homes, devices, statuses_by_home, room_status_by_home, home_settings
            )

            # MiGo/Vaillant settings. These endpoints are optional: vSMART
            # installations may not expose all of them. Failure never affects
            # thermostat control or the legacy readings above.
            module_configs, home_configs = await _async_load_migo_settings(
                self._client, homes, room_settings, static_module_configs
            )
            for modules in module_status_by_home.values():
                for module_id, module in modules.items():
                    module_configs.setdefault(module_id, {}).update(module)
            for rooms in room_status_by_home.values():
                for room_id, room in rooms.items():
                    room_settings.setdefault(room_id, {}).update(room)

            # Diagnostic only: the climate entity uses precisely this lookup.
            # Log numeric temperatures and positional indices, never IDs,
            # account metadata, credentials, or complete API payloads.
            if _LOGGER.isEnabledFor(logging.DEBUG):
                thermostat_index = 0
                for device in devices:
                    for module in device.modules:
                        if getattr(module, "type", None) != "NAThermVaillant":
                            continue
                        legacy_temperature = getattr(
                            getattr(module, "measured", None), "temperature", None
                        )
                        status_temperature = room_temperatures.get(module.id)
                        source = (
                            "homestatus"
                            if status_temperature is not None
                            else "getthermostatsdata_fallback"
                        )
                        chosen_temperature = (
                            status_temperature
                            if status_temperature is not None
                            else legacy_temperature
                        )
                        _LOGGER.debug(
                            "Vaillant room temperature source: thermostat_index=%d "
                            "source=%s homestatus_temperature=%s "
                            "legacy_temperature=%s selected_temperature=%s",
                            thermostat_index,
                            source,
                            status_temperature,
                            legacy_temperature,
                            chosen_temperature,
                        )
                        room_setpoint = room_setpoints.get(module.id)
                        selected = select_climate_setpoint(room_setpoint, module)
                        _LOGGER.debug(
                            "Vaillant setpoint source: thermostat_index=%d "
                            "mode_source=%s selected_mode=%s "
                            "target_source=%s selected_target=%s "
                            "homestatus_mode=%s homestatus_target=%s",
                            thermostat_index,
                            selected.mode_source,
                            selected.mode,
                            selected.temperature_source,
                            selected.temperature,
                            getattr(room_setpoint, "mode", None),
                            getattr(room_setpoint, "temperature", None),
                        )
                        thermostat_index += 1

            date_begin = datetime.now() - timedelta(days=1)
            measurements = {}
            for device in devices:
                for module in device.modules:
                    for measurement_type in (
                        SUPPORTED_ENERGY_MEASUREMENT_TYPES
                        + SUPPORTED_DURATION_MEASUREMENT_TYPES
                    ):
                        try:
                            measurements[(device.id, module.id, measurement_type)] = (
                                await self._client.async_get_measure(
                                    device.id,
                                    module.id,
                                    measurement_type,
                                    MeasurementScale.DAY,
                                    date_begin,
                                )
                            )
                        except RequestUnauthorizedException:
                            raise
                        except ApiException as ex:
                            _LOGGER.warning(
                                "Unable to fetch %s measurements for module %s: %s",
                                measurement_type,
                                module.id,
                                ex,
                            )
                            measurements[(device.id, module.id, measurement_type)] = []

            return VaillantData(
                self._client, homes, devices, measurements, room_temperatures,
                boiler_statuses, room_setpoints, heating_power_requests,
                module_configs, home_configs, home_settings, room_settings,
                room_modes, room_humidities, boiler_modes
            )
        except RequestUnauthorizedException as ex:
            raise ConfigEntryAuthFailed from ex
        except ApiException as ex:
            _LOGGER.exception(ex)
            raise UpdateFailed(f"Error communicating with API: {ex}") from ex


class VaillantDeviceEntity(CoordinatorEntity[VaillantData]):
    """Base class for Vaillant device entities."""

    def __init__(
        self,
        coordinator: DataUpdateCoordinator[VaillantData],
        device_id: str,
    ) -> None:
        """Initialize."""

        super().__init__(coordinator)

        self._device_id = device_id

    @property
    def _client(self) -> ThermostatClient:
        """Return the instance of the client which enables HTTP communication with the API."""

        return self.coordinator.data.client

    @property
    def _home(self) -> Home:
        """Return the home that receives this device's commands."""

        home = target_home(
            self.coordinator.data.homes.values(),
            [module.id for module in self._device.modules],
        )
        if home is None:
            raise HomeAssistantError(UNKNOWN_PLACEMENT_ERROR)
        return home

    @property
    def _optional_home(self) -> Home | None:
        """Return the device's home for reads, or None when it is ambiguous."""

        return target_home(
            self.coordinator.data.homes.values(),
            [module.id for module in self._device.modules],
        )

    @property
    def _home_config(self) -> dict[str, Any]:
        """Return the MiGo home config response, when one is available."""

        home = self._optional_home
        if home is None:
            return {}
        return self.coordinator.data.home_configs.get(home.id, {})

    @property
    def _home_settings(self) -> dict[str, Any]:
        """Return the raw homesdata entry, when one is available."""

        home = self._optional_home
        if home is None:
            return {}
        return self.coordinator.data.home_settings.get(home.id, {})

    @property
    def _module_config(self) -> dict[str, Any]:
        """Return the MiGo module settings for this device."""

        return self.coordinator.data.module_configs.get(self._device_id, {})

    @property
    def _device(self) -> Device:
        """Return the device which this entity represents."""

        return self.coordinator.data.devices[self._device_id]

    @property
    def unique_id(self) -> str:
        """Return a unique ID to use for this entity."""

        return self._device.id

    @property
    def has_entity_name(self) -> bool:
        """Return if entity is using new entity naming conventions."""

        return True

    @property
    def device_info(self) -> dict[str, Any]:
        """Return all device info available for this entity."""

        return gateway_device_info(self._device)


class VaillantSettingsEntity(VaillantDeviceEntity):
    """Base class for MiGo/Vaillant settings attached to the gateway device."""

    # Subclasses must set a suffix that is unique within their platform.
    _settings_unique_id_suffix = ""

    @property
    def unique_id(self) -> str:
        """Return a stable unique ID that does not collide with other platforms."""

        return f"{self._device_id}_{self._settings_unique_id_suffix}"


class VaillantModuleEntity(CoordinatorEntity[VaillantData]):
    """Base class for Vaillant module entities."""

    def __init__(
        self,
        coordinator: DataUpdateCoordinator[VaillantData],
        device_id: str,
        module_id: str,
    ) -> None:
        """Initialize."""

        super().__init__(coordinator)

        self._device_id = device_id
        self._module_id = module_id

    @property
    def _client(self) -> ThermostatClient:
        """Return the instance of the client which enables HTTP communication with the API."""

        return self.coordinator.data.client

    @property
    def _home(self) -> Home:
        """Return the home that receives this module's commands."""

        home = target_home(self.coordinator.data.homes.values(), [self._module_id])
        if home is None:
            raise HomeAssistantError(UNKNOWN_PLACEMENT_ERROR)
        return home

    @property
    def _room(self) -> Room:
        """Return the room that receives this module's commands."""

        room = target_room(self.coordinator.data.homes.values(), self._module_id)
        if room is None:
            raise HomeAssistantError(UNKNOWN_PLACEMENT_ERROR)
        return room

    @property
    def _device(self) -> Device:
        """Return the device which this entity represents."""

        return self.coordinator.data.devices[self._device_id]

    @property
    def _module(self) -> Module:
        """Return the module which this entity represents."""

        return self.coordinator.data.modules[self._module_id]

    @property
    def _module_config(self) -> dict[str, Any]:
        """Return the MiGo module settings/status for this module."""

        return self.coordinator.data.module_configs.get(self._module_id, {})

    @property
    def _home_settings(self) -> dict[str, Any]:
        """Return the raw homesdata entry for this module's home."""

        home = target_home(self.coordinator.data.homes.values(), [self._module_id])
        if home is None:
            return {}
        return self.coordinator.data.home_settings.get(home.id, {})

    @property
    def unique_id(self) -> str:
        """Return a unique ID to use for this entity."""

        return self._module.id

    @property
    def has_entity_name(self) -> bool:
        """Return if entity is using new entity naming conventions."""

        return True

    @property
    def device_info(self) -> dict[str, Any]:
        """Return all device info available for this entity."""

        return module_device_info(
            self.hass, self.coordinator.config_entry.entry_id, self._device, self._module
        )


class VaillantModuleSettingsEntity(VaillantModuleEntity):
    """Base class for MiGo settings/diagnostics attached to a thermostat."""

    # Subclasses must set a suffix unique within their platform.
    _settings_unique_id_suffix = ""

    @property
    def unique_id(self) -> str:
        """Return a stable unique ID that does not collide with other entities."""

        return f"{self._module_id}_{self._settings_unique_id_suffix}"


class VaillantProgramEntity(CoordinatorEntity[VaillantData]):
    """Base class for Vaillant program entities."""

    def __init__(
        self,
        coordinator: DataUpdateCoordinator[VaillantData],
        device_id: str,
        module_id: str,
        program_id: str,
    ) -> None:
        """Initialize."""

        super().__init__(coordinator)

        self._device_id = device_id
        self._module_id = module_id
        self._program_id = program_id

    @property
    def _client(self) -> ThermostatClient:
        """Return the instance of the client which enables HTTP communication with the API."""

        return self.coordinator.data.client

    @property
    def _device(self) -> Device:
        """Return the device which this entity represents."""

        return self.coordinator.data.devices[self._device_id]

    @property
    def _module(self) -> Module:
        """Return the module which this entity represents."""

        return self.coordinator.data.modules[self._module_id]

    @property
    def _program(self) -> Program:
        """Return the program which this entity represents."""

        return self.coordinator.data.programs[self._program_id]

    @property
    def unique_id(self) -> str:
        """Return a unique ID to use for this entity."""

        return self._program.id

    @property
    def has_entity_name(self) -> bool:
        """Return if entity is using new entity naming conventions."""

        return True

    @property
    def device_info(self) -> dict[str, Any]:
        """Return all device info available for this entity."""

        return module_device_info(
            self.hass, self.coordinator.config_entry.entry_id, self._device, self._module
        )


class VaillantMeasurementEntity(CoordinatorEntity[VaillantData]):
    """Base class for Vaillant measurement entities."""

    def __init__(
        self,
        coordinator: DataUpdateCoordinator[VaillantData],
        device_id: str,
        module_id: str,
        measurement_type: MeasurementType,
    ) -> None:
        """Initialize."""

        super().__init__(coordinator)

        self._device_id = device_id
        self._module_id = module_id
        self._measurement_type = measurement_type

    @property
    def _client(self) -> ThermostatClient:
        """Return the instance of the client which enables HTTP communication with the API."""

        return self.coordinator.data.client

    @property
    def _device(self) -> Device:
        """Return the device which this entity represents."""

        return self.coordinator.data.devices[self._device_id]

    @property
    def _module(self) -> Module:
        """Return the module which this entity represents."""

        return self.coordinator.data.modules[self._module_id]

    @property
    def _measurement(self) -> MeasurementItem | None:
        """Return the measurement which this entity represents."""

        measurements = self.coordinator.data.measurements.get(
            (self._device_id, self._module_id, self._measurement_type), []
        )
        if not measurements:
            return None

        return measurements[-1]

    @property
    def unique_id(self) -> str:
        """Return a unique ID to use for this entity."""

        return f"{self._module.id}_{self._measurement_type}"

    @property
    def has_entity_name(self) -> bool:
        """Return if entity is using new entity naming conventions."""

        return True

    @property
    def device_info(self) -> dict[str, Any]:
        """Return all device info available for this entity."""

        return module_device_info(
            self.hass, self.coordinator.config_entry.entry_id, self._device, self._module
        )
