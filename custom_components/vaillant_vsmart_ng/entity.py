"""Vaillant vSMART entity classes."""
import asyncio
from collections.abc import Awaitable, Callable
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
    HomeStatus,
    Room,
    Device,
    Module,
    NonOkResponseException,
    NonRetryableException,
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
from .command_errors import describe_error
from .heating_settings import HeatingSettings, resolve_heating_settings
from .home_targeting import target_home, target_room
from .reported_fields import resolve_module_records, resolve_room_records

UPDATE_INTERVAL = timedelta(minutes=5)

# Seconds before each homesdata read that checks a changed setting. The cloud can take
# a few seconds to report a new value; the command itself is sent only once.
READ_BACK_DELAYS = (0, 3, 7, 10)

UNKNOWN_PLACEMENT_ERROR = (
    "Cannot tell which Vaillant home and room to send this command to: "
    "the account's homes data must list the thermostat in exactly one room"
)

_LOGGER: logging.Logger = logging.getLogger(__package__)


class VaillantData:
    """Class holding data which coordinator provides to the entity."""

    def __init__(self, client: ThermostatClient, homes: list[Home], devices: list[Device],
                 measurements: dict[tuple[str, str, MeasurementType], MeasurementItem],
                 room_temperatures: dict[str, float] | None = None,
                 boiler_statuses: dict[str, bool] | None = None,
                 room_setpoints: dict[str, RoomSetpoint] | None = None,
                 home_statuses: dict[str, HomeStatus] | None = None,
                 heating_settings: dict[str, HeatingSettings] | None = None) -> None:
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
        # homestatus by home ID; a home whose read failed at this refresh is absent.
        self.home_statuses = home_statuses if home_statuses is not None else {}
        # Raw homestatus records by module ID (room_records: the module's room).
        self.module_records = resolve_module_records(self.home_statuses)
        self.room_records = resolve_room_records(homes, self.home_statuses)
        # Settings by home ID. async_change_setting replaces them between refreshes.
        self.heating_settings = (
            heating_settings if heating_settings is not None
            else resolve_heating_settings(homes)
        )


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
        self._setting_lock = asyncio.Lock()
        self._settings_reads = 0

    async def _update_method(self) -> VaillantData:
        """Fetch data from API endpoint.

        This is the place to pre-process the data to lookup tables
        so entities can quickly look up their data.
        """

        settings_reads = self._settings_reads
        try:
            homes = await self._client.async_get_homes_data()
            devices = await self._client.async_get_thermostats_data()

            # Homestatus is optional: failure must not affect boiler controls
            # or other entities. Legacy temperatures and boiler states remain fallback.
            home_statuses = {}
            statuses_by_home = {}
            boiler_statuses_by_home = {}
            for home in homes:
                if not home.id or not any(room.module_ids for room in home.rooms):
                    continue
                try:
                    snapshot = await self._client.async_get_home_status_snapshot(home.id)
                    home_statuses[home.id] = snapshot
                    statuses_by_home[home.id] = snapshot.rooms
                    boiler_statuses_by_home[home.id] = snapshot.boiler_statuses
                except (ApiException, ValueError) as ex:
                    # Do not log exception bodies; they may include account IDs.
                    _LOGGER.warning(
                        "Vaillant homestatus unavailable (%s); using legacy temperatures and boiler states",
                        type(ex).__name__,
                    )
            room_temperatures = resolve_room_temperatures(
                homes, devices, statuses_by_home
            )
            boiler_statuses = resolve_boiler_statuses(
                homes, devices, statuses_by_home, boiler_statuses_by_home
            )
            room_setpoints = resolve_room_setpoints(homes, devices, statuses_by_home)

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
                boiler_statuses, room_setpoints, home_statuses,
                # A setting changed during this refresh was read back after homes.
                self.data.heating_settings
                if self._settings_reads != settings_reads else None,
            )
        except RequestUnauthorizedException as ex:
            raise ConfigEntryAuthFailed from ex
        except ApiException as ex:
            _LOGGER.exception(ex)
            raise UpdateFailed(f"Error communicating with API: {ex}") from ex

    async def async_change_setting(
        self,
        name: str,
        send: Callable[[ThermostatClient], Awaitable[None]],
        is_applied: Callable[[], bool],
    ) -> None:
        """Send one settings command, then read homesdata until it reports the change.

        The command is never sent again and the number of reads is limited. Entities
        only ever show values that homesdata reported. Changes run one at a time, so
        that each check sees its own command.
        """

        async with self._setting_lock:
            try:
                await send(self._client)
            # "from None": the library's exceptions can include raw responses and account
            # IDs, which a traceback would show.
            except (NonOkResponseException, NonRetryableException) as ex:
                _LOGGER.error("Unable to change %s: %s", name, describe_error(ex))
                raise HomeAssistantError(
                    f"Unable to change {name}: the cloud rejected the command"
                ) from None
            except (ApiException, ValueError) as ex:
                _LOGGER.error("No valid answer changing %s: %s", name, describe_error(ex))
                raise HomeAssistantError(
                    f"No valid answer to the command to change {name}. It may have been "
                    "applied: check the value after the next refresh before repeating it"
                ) from None

            for delay in READ_BACK_DELAYS:
                await asyncio.sleep(delay)
                try:
                    homes = await self._client.async_get_homes_data()
                except ApiException as ex:
                    # The library has already repeated the read where that can help.
                    _LOGGER.warning("Unable to check %s: %s", name, describe_error(ex))
                    break
                except (NonOkResponseException, KeyError, ValueError) as ex:
                    _LOGGER.debug("Unable to check %s: %s", name, describe_error(ex))
                    continue
                self._settings_reads += 1
                self.data.heating_settings = resolve_heating_settings(homes)
                self.async_update_listeners()
                if is_applied():
                    return

        raise HomeAssistantError(
            f"The cloud accepted the command to change {name}, but the new value is not "
            "confirmed yet. Check it after the next refresh before repeating it"
        )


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
