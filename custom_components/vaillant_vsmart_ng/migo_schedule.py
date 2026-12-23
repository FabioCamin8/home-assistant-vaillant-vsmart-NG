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
    # A lone module record without an id is taken as the gateway's; one with
    # another id belongs to a different gateway.
    if (
        module is None
        and len(modules) == 1
        and isinstance(modules[0], dict)
        and "id" not in modules[0]
    ):
        module = modules[0]
    if module is None:
        return None
    value = module.get("dhw_enabled")
    return value if isinstance(value, bool) else None


