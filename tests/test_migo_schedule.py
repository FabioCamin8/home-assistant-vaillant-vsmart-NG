"""Tests for MiGo event-schedule and DHW timetable helpers."""

from __future__ import annotations

from pathlib import Path
import importlib.util

source = (
    Path(__file__).resolve().parents[1]
    / "custom_components"
    / "vaillant_vsmart_ng"
    / "migo_schedule.py"
)
spec = importlib.util.spec_from_file_location("vaillant_migo_schedule", source)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_resolve_timetable_zone_wraps_around():
    """A time before the first slot uses the last slot of the week."""

    timetable = [
        {"zone_id": 0, "m_offset": 360},
        {"zone_id": 1, "m_offset": 1200},
    ]
    assert module.resolve_timetable_zone(timetable, 0) == 1
    assert module.resolve_timetable_zone(timetable, 400) == 0
    assert module.resolve_timetable_zone(timetable, 1300) == 1
    assert module.resolve_timetable_zone([], 0) is None


def event_schedule(selected=True, *zones):
    """Build a minimal event schedule."""

    return {
        "id": "event",
        "type": "event",
        "selected": selected,
        "timetable": [{"zone_id": 0, "m_offset": 0}],
        "zones": list(zones),
    }


def test_get_event_schedule_uses_linked_selected_heating_schedule():
    """Linked schedules win over an independently selected event schedule."""

    selected_event = event_schedule(True)
    linked_event = event_schedule(False)
    home = {
        "schedules": [
            {
                "id": "therm",
                "type": "therm",
                "selected": True,
            },
            selected_event,
            linked_event,
        ],
        "linked_schedules": {"therm": "linked"},
    }
    linked_event["id"] = "linked"
    assert module.get_event_schedule(home) is linked_event


def test_get_event_schedule_falls_back_to_selected_event():
    """Without an explicit link, the independently selected event is used."""

    selected_event = event_schedule(True)
    home = {
        "schedules": [
            {"id": "therm", "type": "therm", "selected": True},
            selected_event,
        ]
    }
    assert module.get_event_schedule(home) is selected_event


def test_zone_dhw_enabled():
    """The active zone's module flag is returned."""

    schedule = event_schedule(
        True,
        {
            "id": 0,
            "modules": [
                {"id": "gateway", "dhw_enabled": True},
                {"id": "other", "dhw_enabled": False},
            ],
        },
    )
    assert module.zone_dhw_enabled(schedule, "gateway", 0) is True
    assert module.zone_dhw_enabled(schedule, "unknown", 0) is None
    assert module.zone_dhw_enabled({"timetable": [], "zones": []}, "gateway", 0) is None


def test_zone_dhw_enabled_single_module_needs_matching_or_missing_id():
    """A lone module of another gateway is not used; one without an id is."""

    other = event_schedule(
        True, {"id": 0, "modules": [{"id": "other", "dhw_enabled": True}]}
    )
    assert module.zone_dhw_enabled(other, "gateway", 0) is None
    anonymous = event_schedule(True, {"id": 0, "modules": [{"dhw_enabled": True}]})
    assert module.zone_dhw_enabled(anonymous, "gateway", 0) is True


