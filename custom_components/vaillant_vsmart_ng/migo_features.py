"""MiGo-only values derived from the home mode, room modes and schedules.

They have only been checked on MiGo, so they are kept apart from the fields that
vSMART and MiGo report alike. No Home Assistant or HTTP imports.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

MODE_AWAY = "away"
MODE_FROST_GUARD = "hg"

BOILER_MODE_NORMAL = "normal"
BOILER_MODE_DHW_ONLY = "dhw_only"
BOILER_MODE_FROST_GUARD = "frost_guard"
BOILER_MODES = (BOILER_MODE_NORMAL, BOILER_MODE_DHW_ONLY, BOILER_MODE_FROST_GUARD)


def read_therm_mode(home_record: Mapping[str, Any]) -> str | None:
    """Return the home-level therm_mode (schedule/away/hg), or None if not reported."""

    value = home_record.get("therm_mode")
    return value if isinstance(value, str) and value else None


def read_away_mode(home_record: Mapping[str, Any]) -> bool | None:
    """Return whether Away is active, or None if the home mode is not reported."""

    mode = read_therm_mode(home_record)
    return None if mode is None else mode == MODE_AWAY


def derive_boiler_mode(
    therm_mode: str | None, room_setpoint_modes: Iterable[str | None]
) -> str | None:
    """Return MiGo's quick-action mode, or None if it cannot be determined.

    Frost guard is the home-level mode "hg", whatever the rooms report. Hot water only
    is a room in mode "hg" while the home is not, so without any room mode it cannot be
    ruled out. Anything else is normal. Away is a separate flag.
    """

    if therm_mode is None:
        return None
    if therm_mode == MODE_FROST_GUARD:
        return BOILER_MODE_FROST_GUARD
    reported_modes = {mode for mode in room_setpoint_modes if mode}
    if not reported_modes:
        return None
    if MODE_FROST_GUARD in reported_modes:
        return BOILER_MODE_DHW_ONLY
    return BOILER_MODE_NORMAL
