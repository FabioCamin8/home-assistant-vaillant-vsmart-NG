"""Pure helpers for MiGo timetable/event-schedule resolution."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

MINUTES_PER_WEEK = 10080


def current_week_minutes(now: datetime) -> int:
    """Return minutes elapsed since Monday 00:00 for a local datetime."""

    return now.weekday() * 1440 + now.hour * 60 + now.minute


def resolve_timetable_zone(
    timetable: list[dict[str, Any]], week_minutes: int
) -> int | None:
    """Return the active zone_id for a weekly timetable at a point in the week."""

    if not timetable:
        return None

    week_minutes %= MINUTES_PER_WEEK
    sorted_entries = sorted(
        timetable, key=lambda entry: entry.get("m_offset", 0)
    )
    active = None
    for entry in sorted_entries:
        if entry.get("m_offset", 0) <= week_minutes:
            active = entry
        else:
            break
    if active is None:
        active = sorted_entries[-1]
    return active.get("zone_id")


def _linked_event_schedule_id(
    linked_schedules: Any, therm_schedule_id: str
) -> str | None:
    """Best-effort lookup of the event schedule paired with a therm schedule."""

    if isinstance(linked_schedules, dict):
        if therm_schedule_id in linked_schedules:
            return str(linked_schedules[therm_schedule_id])
        for key, value in linked_schedules.items():
            if value == therm_schedule_id:
                return str(key)
        return None

    if isinstance(linked_schedules, list):
        for entry in linked_schedules:
            ids: list[Any] = []
            if isinstance(entry, dict):
                ids = list(entry.values())
            elif isinstance(entry, (list, tuple)):
                ids = list(entry)
            if therm_schedule_id in ids:
                others = [item for item in ids if item != therm_schedule_id]
                if others:
                    return str(others[0])
    return None


def get_event_schedule(home: Mapping[str, Any]) -> dict[str, Any] | None:
    """Return the DHW (event) schedule paired with the active heating schedule."""

    schedules = home.get("schedules", [])
    if not isinstance(schedules, list):
        return None
    therm_schedules = [
        schedule
        for schedule in schedules
        if isinstance(schedule, dict) and schedule.get("type") == "therm"
    ]
    event_schedules = [
        schedule
        for schedule in schedules
        if isinstance(schedule, dict) and schedule.get("type") == "event"
    ]

    selected_therm = next(
        (schedule for schedule in therm_schedules if schedule.get("selected")),
        None,
    )
    linked_schedules = home.get("linked_schedules")
    if selected_therm is not None and selected_therm.get("id") is not None:
        linked_id = _linked_event_schedule_id(
            linked_schedules, str(selected_therm.get("id"))
        )
        if linked_id is not None:
            for schedule in event_schedules:
                if str(schedule.get("id")) == linked_id:
                    return schedule

    return next(
        (schedule for schedule in event_schedules if schedule.get("selected")),
        None,
    )


def zone_dhw_enabled(
    schedule: Mapping[str, Any], module_id: str, week_minutes: int
) -> bool | None:
    """Return the active zone's dhw_enabled flag for the given module."""

    timetable = schedule.get("timetable")
    if not isinstance(timetable, list):
        return None
    zone_id = resolve_timetable_zone(timetable, week_minutes)
    if zone_id is None:
        return None

    zones = schedule.get("zones")
    if not isinstance(zones, list):
        return None
    zone = next(
        (
            candidate
            for candidate in zones
            if isinstance(candidate, dict) and candidate.get("id") == zone_id
        ),
        None,
    )
    if zone is None:
        return None

    modules = zone.get("modules")
    if not isinstance(modules, list):
        return None
    module = next(
        (
            candidate
            for candidate in modules
            if isinstance(candidate, dict) and candidate.get("id") == module_id
        ),
        None,
    )
    if module is None and len(modules) == 1 and isinstance(modules[0], dict):
        module = modules[0]
    if module is None:
        return None
    value = module.get("dhw_enabled")
    return value if isinstance(value, bool) else None


def _normalize_room(room: Mapping[str, Any]) -> dict[str, Any]:
    """Convert a read-model room record to the synchomeschedule room shape."""

    result = {
        key: value
        for key, value in room.items()
        if key not in ("room_id", "temp")
    }
    if "id" not in result and "room_id" in room:
        result["id"] = room["room_id"]
    if (
        "therm_setpoint_temperature" not in result
        and "temp" in room
    ):
        result["therm_setpoint_temperature"] = room["temp"]
    return result


def _normalize_zone(zone: Mapping[str, Any]) -> dict[str, Any]:
    """Convert a read-model zone to the synchomeschedule zone shape."""

    result = {
        key: value
        for key, value in zone.items()
        if key not in ("rooms", "rooms_temp")
    }
    rooms = zone.get("rooms")
    normalized = [
        _normalize_room(room)
        for room in rooms
        if isinstance(room, Mapping)
    ] if isinstance(rooms, list) else []
    if not normalized:
        rooms_temp = zone.get("rooms_temp")
        if isinstance(rooms_temp, list):
            for room in rooms_temp:
                if not isinstance(room, Mapping):
                    continue
                normalized.append(
                    {
                        key: value
                        for key, value in (
                            ("id", room.get("room_id")),
                            (
                                "therm_setpoint_temperature",
                                room.get("temp"),
                            ),
                        )
                        if value is not None
                    }
                )
    result["rooms"] = normalized
    return result


def build_sync_schedule_payload(
    schedule: Mapping[str, Any],
    *,
    home_id: str,
    app_identifier: str,
    schedule_id: str | None = None,
) -> dict[str, Any]:
    """Build the verified POST /api/synchomeschedule payload.

    The read model uses zones[].rooms_temp[] with room_id/temp; the write
    model uses zones[].rooms[] with id/therm_setpoint_temperature. Both
    shapes are accepted here.
    """

    target_id = (
        schedule_id
        or schedule.get("schedule_id")
        or schedule.get("id")
    )
    if target_id is None:
        raise ValueError("A schedule id is required")

    zones = schedule.get("zones")
    normalized_zones = (
        [
            _normalize_zone(zone)
            for zone in zones
            if isinstance(zone, Mapping)
        ]
        if isinstance(zones, list)
        else []
    )
    payload: dict[str, Any] = {
        "default": bool(schedule.get("default", False)),
        "name": str(schedule.get("name") or ""),
        "zones": normalized_zones,
        "timetable": schedule.get("timetable", []),
        "selected": bool(schedule.get("selected", False)),
        "schedule_type": schedule.get("schedule_type")
        or schedule.get("type")
        or "therm",
        "schedule_id": str(target_id),
        "app_identifier": app_identifier,
        "home_id": home_id,
        "timetable_sunset": schedule.get("timetable_sunset", []),
        "timetable_sunrise": schedule.get("timetable_sunrise", []),
    }
    for key in ("hg_temp", "away_temp"):
        if key in schedule:
            payload[key] = schedule[key]
    return payload
