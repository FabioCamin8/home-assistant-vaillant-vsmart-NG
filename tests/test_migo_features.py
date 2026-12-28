"""Pure tests for the MiGo-only values."""

from custom_components.vaillant_vsmart_ng.migo_features import (
    derive_boiler_mode,
    read_away_mode,
    read_therm_mode,
)


def test_boiler_mode_from_home_and_room_modes():
    """Home frost guard wins; a room in frost guard means hot water only."""

    assert derive_boiler_mode("hg", ["hg"]) == "frost_guard"
    assert derive_boiler_mode("hg", []) == "frost_guard"
    assert derive_boiler_mode("schedule", ["home", "hg"]) == "dhw_only"
    assert derive_boiler_mode("schedule", ["manual", None]) == "normal"
    assert derive_boiler_mode("away", ["away"]) == "normal"


def test_boiler_mode_needs_a_room_mode_unless_the_home_is_in_frost_guard():
    """Without any room mode, hot water only cannot be ruled out."""

    for room_modes in ([], [None], [None, None], [""]):
        assert derive_boiler_mode("schedule", room_modes) is None
        assert derive_boiler_mode("away", room_modes) is None
        assert derive_boiler_mode("hg", room_modes) == "frost_guard"
        assert derive_boiler_mode(None, room_modes) is None


def test_missing_home_mode_is_not_a_mode():
    """Without a valid home mode nothing is derived."""

    for record in ({}, {"therm_mode": None}, {"therm_mode": ""}, {"therm_mode": 1}):
        assert read_therm_mode(record) is None
        assert read_away_mode(record) is None
    assert derive_boiler_mode(None, ["hg"]) is None


def test_away_mode_false_is_a_value():
    """Schedule mode reports Away as off, not as missing."""

    assert read_away_mode({"therm_mode": "schedule"}) is False
    assert read_away_mode({"therm_mode": "away"}) is True
