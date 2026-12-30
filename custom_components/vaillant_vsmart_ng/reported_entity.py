"""Entities created only once the API has reported a valid value for their field.

Three cases are kept apart:

- never reported: the entity is not created, and the field is checked again at each
  refresh, so it appears later without a reload;
- homestatus not readable at this refresh: the entity is unavailable and recovers by itself;
- missing from a successful response, after it was reported: the state is unknown.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util
from vaillant_netatmo_api_ng import MIGO_PROFILE, Home, HomeStatus, api_number

from .entity import VaillantCoordinator, VaillantData
from .home_targeting import target_home, target_room
from .migo_features import derive_boiler_mode, read_away_mode, read_therm_mode
from .migo_schedule import current_week_minutes, get_event_schedule, zone_dhw_enabled

# Both take the data of the last refresh and the ID of the gateway or thermostat.
ValueFn = Callable[[VaillantData, str], Any]
AvailableFn = Callable[[VaillantData, str], bool]


@dataclass(frozen=True, kw_only=True)
class ReportedField:
    """Where an entity reads its value, and whether that source was readable."""

    value_fn: ValueFn
    available_fn: AvailableFn = lambda data, subject_id: True


class ReportedFieldEntity:
    """Mixin for a gateway or thermostat entity described by a ReportedField.

    The unique ID is the device or module ID followed by the description's key.
    """

    def __init__(
        self, coordinator: VaillantCoordinator, description: Any, *ids: str
    ) -> None:
        """Initialize with the gateway ID and, for a thermostat, its module ID."""

        super().__init__(coordinator, *ids)
        self.entity_description = description
        self._subject_id = ids[-1]

    @property
    def reported_value(self) -> Any:
        """Return the value of the last refresh, or None if it was not reported."""

        return self.entity_description.value_fn(self.coordinator.data, self._subject_id)

    @property
    def unique_id(self) -> str:
        """Return the unique ID to use for this entity."""

        return f"{self._subject_id}_{self.entity_description.key}"

    @property
    def available(self) -> bool:
        """Return whether the source of the value could be read."""

        return super().available and self.entity_description.available_fn(
            self.coordinator.data, self._subject_id
        )


def async_add_reported_entities(
    entry: ConfigEntry,
    coordinator: VaillantCoordinator,
    async_add_entities: AddEntitiesCallback,
    candidates: Iterable[ReportedFieldEntity],
) -> None:
    """Add each candidate once, at the first refresh that reports its value."""

    pending = list(candidates)

    @callback
    def async_discover() -> None:
        reported = [entity for entity in pending if entity.reported_value is not None]
        if reported:
            pending[:] = [entity for entity in pending if entity not in reported]
            async_add_entities(reported)

    async_discover()
    entry.async_on_unload(coordinator.async_add_listener(async_discover))


def async_add_reported_settings(
    entry: ConfigEntry,
    coordinator: VaillantCoordinator,
    async_add_entities: AddEntitiesCallback,
    find: Callable[[VaillantData], Iterable[Any]],
) -> None:
    """Add each setting that find returns once, at the first refresh that reports it.

    Unlike a fixed list of candidates, find also sees homes and rooms that homesdata
    lists only later.
    """

    added: set[str] = set()

    @callback
    def async_discover() -> None:
        reported = [
            entity
            for entity in find(coordinator.data)
            if entity.unique_id not in added and entity.reported_value is not None
        ]
        if reported:
            added.update(entity.unique_id for entity in reported)
            async_add_entities(reported)

    async_discover()
    entry.async_on_unload(coordinator.async_add_listener(async_discover))


def thermostats(data: VaillantData) -> list[tuple[str, str]]:
    """Return the gateway and module ID of every thermostat."""

    return [
        (device.id, module.id)
        for device in data.devices.values()
        for module in device.modules
        if getattr(module, "type", None) == "NAThermVaillant"
    ]


def homes_with_gateway(data: VaillantData) -> dict[str, str]:
    """Return one gateway ID for each home, to attach the home's entities to."""

    gateways: dict[str, str] = {}
    for device_id in sorted(data.devices):
        home = _gateway_home(data, device_id)
        if home is not None and home.id:
            gateways.setdefault(home.id, device_id)
    return gateways


def rooms_with_thermostat(
    data: VaillantData,
) -> dict[tuple[str, str], tuple[str, str]]:
    """Return one (gateway, thermostat) ID pair for each (home, room) ID pair."""

    rooms: dict[tuple[str, str], tuple[str, str]] = {}
    for device_id, module_id in sorted(thermostats(data)):
        home = target_home(data.homes.values(), [module_id])
        room = target_room(data.homes.values(), module_id)
        if home is not None and home.id and room is not None and room.id:
            rooms.setdefault((home.id, room.id), (device_id, module_id))
    return rooms


def is_migo(coordinator: VaillantCoordinator) -> bool:
    """Return whether the account uses the MiGo app's client ID."""

    return coordinator.data.client.profile == MIGO_PROFILE


def has_module_record(data: VaillantData, subject_id: str) -> bool:
    """Return whether homestatus reported this gateway or thermostat."""

    return subject_id in data.module_records


def has_room_record(data: VaillantData, module_id: str) -> bool:
    """Return whether homestatus reported the thermostat's room."""

    return module_id in data.room_records


def module_field(key: str, parse: Callable[[Any], Any]) -> ValueFn:
    """Read a homestatus module field; parse returns None for an invalid value."""

    return lambda data, subject_id: parse(
        data.module_records.get(subject_id, {}).get(key)
    )


def room_number(key: str) -> ValueFn:
    """Read a numeric homestatus room field, ignoring rooms reported unreachable."""

    def value(data: VaillantData, module_id: str) -> float | None:
        record = data.room_records.get(module_id, {})
        return None if record.get("reachable") is False else api_number(record.get(key))

    return value


def _gateway_home(data: VaillantData, device_id: str) -> Home | None:
    """Return the gateway's home, or None when it is ambiguous."""

    device = data.devices.get(device_id)
    if device is None:
        return None
    return target_home(data.homes.values(), [module.id for module in device.modules])


def gateway_home_status(data: VaillantData, device_id: str) -> HomeStatus | None:
    """Return the homestatus of the gateway's home, or None if it was not readable."""

    home = _gateway_home(data, device_id)
    return None if home is None else data.home_statuses.get(home.id)


def gateway_reachable(data: VaillantData, device_id: str) -> bool | None:
    """Return the gateway's reachability from homestatus, else from homesdata.

    The tested MiGo account reports it for the gateway only in homesdata.
    """

    value = data.module_records.get(device_id, {}).get("reachable")
    if isinstance(value, bool):
        return value
    home = _gateway_home(data, device_id)
    modules = None if home is None else home.record.get("modules")
    if not isinstance(modules, list):
        return None
    values = [
        module.get("reachable")
        for module in modules
        if isinstance(module, dict) and module.get("id") == device_id
    ]
    # Repeated records count only if they agree.
    if not values or any(value is not values[0] for value in values):
        return None
    return values[0] if isinstance(values[0], bool) else None


def boiler_mode(data: VaillantData, device_id: str) -> str | None:
    """MiGo: quick-action mode from the home mode and the room modes."""

    status = gateway_home_status(data, device_id)
    if status is None:
        # Without the room modes, hot water only would look like normal.
        return None
    return derive_boiler_mode(
        read_therm_mode(_gateway_home(data, device_id).record),
        [room.setpoint_mode for room in status.rooms.values()],
    )


def away_mode(data: VaillantData, device_id: str) -> bool | None:
    """MiGo: whether the home is in Away mode."""

    home = _gateway_home(data, device_id)
    return None if home is None else read_away_mode(home.record)


def dhw_schedule(data: VaillantData, device_id: str) -> bool | None:
    """MiGo: whether the hot water schedule is on now; always off during Away.

    None if the schedule is on but the home mode is not reported, because Away might
    be suppressing it.
    """

    home = _gateway_home(data, device_id)
    schedule = None if home is None else get_event_schedule(home.record)
    if schedule is None:
        return None
    enabled = zone_dhw_enabled(
        schedule, device_id, current_week_minutes(dt_util.now())
    )
    if not enabled:
        return enabled
    away = read_away_mode(home.record)
    return None if away is None else not away
