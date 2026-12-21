"""Tests for the pure MiGo conversion and room-mapping helpers."""

from __future__ import annotations

from types import SimpleNamespace as Obj
from pathlib import Path
import importlib.util

source = (
    Path(__file__).resolve().parents[1]
    / "custom_components"
    / "vaillant_vsmart_ng"
    / "migo_features.py"
)
spec = importlib.util.spec_from_file_location("vaillant_migo_features", source)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_heating_curve_uses_api_scale():
    """The web app edits 0-5 and the API stores 0-50."""

    assert module.heating_curve_to_api(2.6) == 26
    assert module.api_to_heating_curve(26) == 2.6
    assert module.read_heating_curve({"heating_curve_slope": 26}) == 2.6


def test_heating_curve_accepts_both_observed_field_names():
    """A UI-scaled legacy field must not be divided twice."""

    assert module.read_heating_curve({"heating_curve": 2.6}) == 2.6
    assert module.read_heating_curve({"heating_curve": 26}) == 2.6
    assert module.read_heating_curve({}) is None


def test_hysteresis_round_trips():
    """API high_deadband = UI hysteresis * 10 - 1."""

    assert module.hysteresis_to_api(0.4) == 3
    assert module.api_to_hysteresis(3) == 0.4
    assert module.read_hysteresis({"simple_heating_algo_deadband": 19}) == 2.0


def test_pid_period_uses_non_linear_api_codes():
    """The API period codes do not equal the displayed minutes."""

    assert module.pid_period_api_from_minutes(2) == 10
    assert module.pid_period_api_from_minutes(7) == 50
    assert module.pid_period_minutes_from_api(50) == 7
    assert module.pid_period_minutes_from_api(11) is None


def test_home_level_settings():
    """Heating type, anticipation and default duration come from homesdata."""

    home = {
        "therm_heating_type": "radiator",
        "anticipation": True,
        "therm_setpoint_default_duration": 180,
    }
    assert module.read_heating_type(home) == "radiator"
    assert module.read_heating_type({"therm_heating_type": "subfloor"}) == "subfloor"
    assert module.read_anticipation(home) is True
    assert module.read_default_setpoint_duration(home) == 180
    assert module.read_anticipation({}) is False
    assert module.read_default_setpoint_duration({}) is None


def status_response(*rooms, home_id="h1"):
    """Build a minimal homestatus response."""

    return {
        "status": "ok",
        "body": {"home": {"id": home_id, "rooms": list(rooms), "modules": []}},
    }


def test_extract_room_heating_power():
    """The percentage is taken from rooms and conflicting records are dropped."""

    response = status_response(
        {"id": "r1", "heating_power_request": 42, "reachable": True},
        {"id": "r2", "heating_power_request": 0, "reachable": False},
        {"id": "r3", "heating_power_request": 10, "reachable": True},
        {"id": "r3", "heating_power_request": 11, "reachable": True},
        {"id": "r4", "heating_power_request": "not-a-number"},
    )
    assert module.extract_room_heating_power(response, "h1") == {"r1": 42.0}
    assert module.extract_room_heating_power(response, "other") == {}
    assert module.extract_room_heating_power({"status": "error"}) == {}


def test_extract_room_and_module_statuses():
    """Raw rooms and modules are available for humidity and diagnostics."""

    response = status_response(
        {"id": "r1", "humidity": 55, "reachable": True},
        {"id": "r2", "humidity": "bad"},
    )
    response["body"]["home"]["modules"] = [
        {"id": "gateway", "boiler_error": ["maintenance"], "ebus_error": True},
        {"id": "gateway", "boiler_error": []},
    ]
    assert module.extract_room_statuses(response, "h1") == {
        "r1": {"id": "r1", "humidity": 55, "reachable": True},
        "r2": {"id": "r2", "humidity": "bad"},
    }
    assert module.extract_module_statuses(response, "h1") == {
        "gateway": {"id": "gateway", "boiler_error": []}
    }
    assert module.extract_room_statuses(response, "other") == {}


def test_boiler_mode_derivation():
    """MiGo quick-action mode is derived from home and room modes."""

    assert module.derive_boiler_mode("schedule", ["home"]) == "normal"
    assert module.derive_boiler_mode("schedule", ["hg"]) == "dhw_only"
    assert module.derive_boiler_mode("hg", ["home"]) == "frost_guard"
    assert module.derive_boiler_mode("away", ["hg"]) == "dhw_only"


def test_home_mode_helpers():
    """Away state and return time come from homesdata fields."""

    assert module.read_therm_mode({"therm_mode": "away"}) == "away"
    assert module.read_away_mode({"therm_mode": "away"}) is True
    assert module.read_away_mode({"therm_mode": "schedule"}) is False
    assert module.read_away_until(
        {"therm_mode": "away", "therm_mode_endtime": 1234}
    ) == 1234
    assert module.read_away_until(
        {"therm_mode": "schedule", "therm_mode_endtime": 1234}
    ) is None
    assert module.read_away_until(
        {"therm_mode": "away", "therm_mode_endtime": 0}
    ) is None


def home(home_id, *rooms):
    """Build a minimal Home fixture."""

    return Obj(id=home_id, rooms=list(rooms))


def room(room_id, *module_ids):
    """Build a minimal Room fixture."""

    return Obj(id=room_id, module_ids=list(module_ids))


def device(*modules):
    """Build a minimal Device fixture."""

    return Obj(
        modules=[
            Obj(id=module_id, type=module_type)
            for module_id, module_type in modules
        ]
    )


def test_resolve_room_values_maps_by_topology():
    """Values follow room.module_ids, never list order."""

    homes = [home("h1", room("r1", "th1"), room("r2", "th2"))]
    devices = [device(("th1", "NAThermVaillant"), ("th2", "NAThermVaillant"))]
    result = module.resolve_room_values(
        homes, devices, {"h1": {"r1": 20.0, "r2": 40.0}}
    )
    assert result == {"th1": 20.0, "th2": 40.0}


def test_resolve_room_values_drops_conflicts():
    """A thermostat listed in two rooms with different values is omitted."""

    homes = [
        home(
            "h1",
            room("r1", "th1"),
            room("r2", "th1"),
        )
    ]
    devices = [device(("th1", "NAThermVaillant"))]
    result = module.resolve_room_values(
        homes, devices, {"h1": {"r1": 20.0, "r2": 40.0}}
    )
    assert result == {}
