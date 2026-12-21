"""Pure helpers for MiGo / Vaillant settings and room measurements.

The values and units here were extracted from the MiGo Android app's settings
web application (settings.migo-thermostat.com) and the app's Netatmo Energy
API usage. They deliberately contain no Home Assistant or HTTP imports so the
conversions can be tested in isolation.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from math import isfinite
from typing import Any

# Heating curve: the settings web app edits 0.0-5.0 in 0.1 steps and sends
# `slope = value * 10` to /api/changeheatingcurve. 2.6 is the app's own
# "automatic/default" slope.
HEATING_CURVE_DEFAULT = 2.6
HEATING_CURVE_MIN = 0.0
HEATING_CURVE_MAX = 5.0
HEATING_CURVE_STEP = 0.1

# Hysteresis: UI 0.1-2.0 C, API high_deadband = UI * 10 - 1.
HYSTERESIS_DEFAULT = 0.1
HYSTERESIS_MIN = 0.1
HYSTERESIS_MAX = 2.0
HYSTERESIS_STEP = 0.1

# PID minimum heating time: UI 2-7 minutes; API period codes are not linear.
PID_PERIOD_MIN = 2
PID_PERIOD_MAX = 7
PID_PERIOD_STEP = 1
PID_PERIOD_API_TO_MINUTES: dict[int, int] = {
    10: 2,
    18: 3,
    24: 4,
    32: 5,
    40: 6,
    50: 7,
}
PID_PERIOD_MINUTES_TO_API: dict[int, int] = {
    minutes: period for period, minutes in PID_PERIOD_API_TO_MINUTES.items()
}

HEATING_TYPE_OPTIONS = ("radiator", "subfloor", "unknown")
HEATING_ALGORITHM_OPTIONS = ("simple_algo", "pid_algo")
DHW_CONTROL_OPTIONS = ("water_tank", "instantaneous")

HEATING_POWER_REQUEST = "heating_power_request"

MODE_SCHEDULE = "schedule"
MODE_AWAY = "away"
MODE_FROST_GUARD = "hg"
MODE_MANUAL = "manual"
MODE_HOME = "home"
MODE_OFF = "off"
MODE_MAX = "max"

BOILER_MODE_NORMAL = "normal"
BOILER_MODE_DHW_ONLY = "dhw_only"
BOILER_MODE_FROST_GUARD = "frost_guard"


def _as_number(value: Any) -> float | None:
    """Return a finite real number, rejecting booleans and other JSON types."""

    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if isfinite(number) else None
    if isinstance(value, str):
        try:
            number = float(value)
        except ValueError:
            return None
        return number if isfinite(number) else None
    return None


def heating_curve_to_api(value: float) -> int:
    """Convert the UI heating curve (0.0-5.0) to the API integer (0-50)."""

    return max(0, min(50, int(round(float(value) * 10))))


def api_to_heating_curve(value: Any) -> float | None:
    """Convert an API heating curve value to the UI scale."""

    number = _as_number(value)
    if number is None:
        return None
    return number / 10


def read_heating_curve(config: Mapping[str, Any]) -> float | None:
    """Read a module's heating curve, supporting the app's two field names.

    The settings web app reads `heating_curve_slope` (API scale). Some
    captures/model definitions use `heating_curve`; accept both, treating a
    value <= 5 as already being on the UI scale.
    """

    if "heating_curve_slope" in config:
        value = api_to_heating_curve(config.get("heating_curve_slope"))
        if value is not None:
            return value

    value = _as_number(config.get("heating_curve"))
    if value is None:
        return None
    return value if value <= HEATING_CURVE_MAX else value / 10


def hysteresis_to_api(value: float) -> int:
    """Convert a UI hysteresis threshold (C) to the API high_deadband."""

    return max(0, min(19, int(round(float(value) * 10)) - 1))


def api_to_hysteresis(value: Any) -> float | None:
    """Convert an API high_deadband to the UI hysteresis threshold."""

    number = _as_number(value)
    if number is None:
        return None
    return (number + 1) / 10


def read_hysteresis(config: Mapping[str, Any]) -> float | None:
    """Read the simple-heating-algorithm hysteresis threshold."""

    for key in ("simple_heating_algo_deadband", "high_deadband"):
        if key in config:
            return api_to_hysteresis(config.get(key))
    return None


def read_heating_algorithm(config: Mapping[str, Any]) -> str:
    """Read the active heating algorithm, defaulting to the app's simple mode."""

    value = config.get("therm_heating_algorithm")
    if isinstance(value, str) and value in HEATING_ALGORITHM_OPTIONS:
        return value
    return "simple_algo"


def pid_period_minutes_from_api(value: Any) -> int | None:
    """Convert the API PID period code to the minutes shown by the app."""

    number = _as_number(value)
    if number is None:
        return None
    return PID_PERIOD_API_TO_MINUTES.get(int(number))


def pid_period_api_from_minutes(value: float) -> int:
    """Convert the UI PID period in minutes to the API period code."""

    return PID_PERIOD_MINUTES_TO_API[int(round(float(value)))]


def read_heating_type(
    home_config: Mapping[str, Any] | None,
    module_config: Mapping[str, Any] | None = None,
) -> str | None:
    """Read the heating type, preferring the home value used by the app."""

    for source in (home_config, module_config):
        if source and source.get("therm_heating_type"):
            return str(source["therm_heating_type"])
    return None


def read_anticipation(home_config: Mapping[str, Any] | None) -> bool:
    """Return whether heating anticipation is enabled for the home."""

    return bool(home_config and home_config.get("anticipation"))


def read_default_setpoint_duration(
    home_config: Mapping[str, Any] | None,
) -> int | None:
    """Read the default manual-setpoint duration in minutes."""

    value = _as_number((home_config or {}).get("therm_setpoint_default_duration"))
    return int(value) if value is not None else None


def read_therm_mode(home_config: Mapping[str, Any] | None) -> str | None:
    """Read the home-level therm_mode (schedule/away/hg)."""

    value = (home_config or {}).get("therm_mode")
    return value if isinstance(value, str) and value else None


def read_away_mode(home_config: Mapping[str, Any] | None) -> bool:
    """Return whether home-level Away mode is active."""

    return read_therm_mode(home_config) == MODE_AWAY


def read_away_until(
    home_config: Mapping[str, Any] | None,
) -> int | None:
    """Return the Unix return time while Away is active, otherwise None."""

    if not read_away_mode(home_config):
        return None
    value = _as_number((home_config or {}).get("therm_mode_endtime"))
    if value is None or value <= 0:
        return None
    return int(value)


def derive_boiler_mode(
    therm_mode: str | None,
    room_setpoint_modes: Iterable[str | None],
) -> str:
    """Derive MiGo's quick-action mode from home and room setpoint modes.

    Frost guard is the home-level `therm_mode == "hg"`. DHW-only is a room
    in `therm_setpoint_mode == "hg"` while the home itself is not in frost
    guard. Anything else is Normal. Away is an independent, orthogonal flag.
    """

    modes = [mode for mode in room_setpoint_modes if mode]
    if therm_mode == MODE_FROST_GUARD:
        return BOILER_MODE_FROST_GUARD
    if MODE_FROST_GUARD in modes:
        return BOILER_MODE_DHW_ONLY
    return BOILER_MODE_NORMAL


def _status_home(
    response: Mapping[str, Any], expected_home_id: str | None = None
) -> Mapping[str, Any] | None:
    """Return the home object from a successful homestatus response."""

    if response.get("status") != "ok":
        return None
    body = response.get("body")
    if not isinstance(body, Mapping):
        return None
    home = body.get("home")
    if not isinstance(home, Mapping):
        data = body.get("data")
        home = data.get("home") if isinstance(data, Mapping) else None
    if not isinstance(home, Mapping):
        return None
    if expected_home_id is not None and home.get("id") != expected_home_id:
        return None
    return home


def extract_room_statuses(
    response: Mapping[str, Any], expected_home_id: str | None = None
) -> dict[str, dict[str, Any]]:
    """Return raw homestatus room records, last record per room ID."""

    home = _status_home(response, expected_home_id)
    if home is None:
        return {}
    rooms = home.get("rooms")
    if not isinstance(rooms, list):
        return {}
    result: dict[str, dict[str, Any]] = {}
    for room in rooms:
        if not isinstance(room, Mapping):
            continue
        room_id = room.get("id")
        if isinstance(room_id, str) and room_id:
            result[room_id] = dict(room)
    return result


def extract_module_statuses(
    response: Mapping[str, Any], expected_home_id: str | None = None
) -> dict[str, dict[str, Any]]:
    """Return raw homestatus module records, last record per module ID."""

    home = _status_home(response, expected_home_id)
    if home is None:
        return {}
    modules = home.get("modules")
    if not isinstance(modules, list):
        return {}
    result: dict[str, dict[str, Any]] = {}
    for module in modules:
        if not isinstance(module, Mapping):
            continue
        module_id = module.get("id")
        if isinstance(module_id, str) and module_id:
            result[module_id] = dict(module)
    return result


def extract_room_heating_power(
    response: Mapping[str, Any], expected_home_id: str | None = None
) -> dict[str, float]:
    """Extract current per-room heating_power_request percentages.

    homestatus exposes this only as a current value per room (the app's
    "Heating Power Request"), not as a historical measure. Unreachable rooms
    and conflicting duplicate room records are omitted.
    """

    home = _status_home(response, expected_home_id)
    if home is None:
        return {}

    rooms = home.get("rooms")
    if not isinstance(rooms, list):
        return {}

    readings: dict[str, float] = {}
    rejected: set[str] = set()
    for room in rooms:
        if not isinstance(room, Mapping):
            continue
        room_id = room.get("id")
        if not isinstance(room_id, str) or not room_id or room_id in rejected:
            continue
        if room.get("reachable") is False:
            continue
        value = _as_number(room.get(HEATING_POWER_REQUEST))
        if value is None:
            continue
        if room_id in readings and readings[room_id] != value:
            readings.pop(room_id, None)
            rejected.add(room_id)
            continue
        readings[room_id] = value
    return readings


def resolve_room_values(
    homes: Iterable[Any],
    devices: Iterable[Any],
    values_by_home: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """Map unambiguous per-room values to thermostat module IDs.

    The topology comes from homesdata rooms[].module_ids. Conflicting values
    for the same module are dropped rather than guessed.
    """

    thermostat_ids = {
        module.id
        for device in devices
        for module in device.modules
        if getattr(module, "type", None) == "NAThermVaillant" and module.id
    }
    values: dict[str, Any] = {}
    ambiguous: set[str] = set()

    for home in homes:
        room_values = values_by_home.get(home.id, {})
        for room in home.rooms:
            if not room.id or room.id not in room_values:
                continue
            value = room_values[room.id]

            for module_id in room.module_ids:
                if module_id not in thermostat_ids or module_id in ambiguous:
                    continue
                if module_id in values and values[module_id] != value:
                    values.pop(module_id, None)
                    ambiguous.add(module_id)
                else:
                    values[module_id] = value

    return values
