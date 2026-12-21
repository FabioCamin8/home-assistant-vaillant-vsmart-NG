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


def test_build_sync_schedule_payload_converts_rooms_temp():
    """The verified sync payload uses rooms, not rooms_temp."""

    schedule = {
        "id": "schedule",
        "type": "therm",
        "name": "Winter",
        "selected": True,
        "default": False,
        "away_temp": 18,
        "hg_temp": 7,
        "zones": [
            {
                "id": "zone",
                "name": "Night",
                "type": 1,
                "rooms_temp": [
                    {"room_id": "room", "temp": 17}
                ],
                "modules": [],
            }
        ],
        "timetable": [{"zone_id": "zone", "m_offset": 0}],
    }

    payload = module.build_sync_schedule_payload(
        schedule,
        home_id="home",
        app_identifier="app_thermostat_sdbg",
    )

    assert payload["schedule_id"] == "schedule"
    assert payload["schedule_type"] == "therm"
    assert payload["home_id"] == "home"
    assert payload["app_identifier"] == "app_thermostat_sdbg"
    assert payload["name"] == "Winter"
    assert payload["selected"] is True
    assert payload["default"] is False
    assert payload["away_temp"] == 18
    assert payload["hg_temp"] == 7
    assert payload["zones"] == [
        {
            "id": "zone",
            "name": "Night",
            "type": 1,
            "modules": [],
            "rooms": [
                {
                    "id": "room",
                    "therm_setpoint_temperature": 17,
                }
            ],
        }
    ]
    assert "rooms_temp" not in payload["zones"][0]
    assert payload["timetable"] == [{"zone_id": "zone", "m_offset": 0}]
    assert payload["timetable_sunset"] == []
    assert payload["timetable_sunrise"] == []


def test_build_sync_schedule_payload_prefers_existing_rooms():
    """A read zone with both rooms and rooms_temp reuses rooms."""

    schedule = {
        "id": "schedule",
        "type": "therm",
        "zones": [
            {
                "id": "zone",
                "type": 0,
                "rooms": [
                    {
                        "id": "room",
                        "therm_setpoint_temperature": 20,
                    }
                ],
                "rooms_temp": [
                    {"room_id": "room", "temp": 18}
                ],
            }
        ],
        "timetable": [],
    }

    payload = module.build_sync_schedule_payload(
        schedule,
        home_id="home",
        app_identifier="app_thermostat_sdbg",
        schedule_id="override",
    )

    assert payload["schedule_id"] == "override"
    assert payload["zones"][0]["rooms"] == [
        {
            "id": "room",
            "therm_setpoint_temperature": 20,
        }
    ]


def test_build_sync_schedule_payload_requires_id():
    """Without a target id the service cannot build a sync payload."""

    try:
        module.build_sync_schedule_payload(
            {"zones": []},
            home_id="home",
            app_identifier="app_thermostat_sdbg",
        )
    except ValueError:
        pass
    else:
        raise AssertionError("expected ValueError")
