"""Tests for the read-only MiGo dump helper."""

from __future__ import annotations

from pathlib import Path
import importlib.util

source = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "migo_readonly_dump.py"
)
spec = importlib.util.spec_from_file_location("migo_readonly_dump", source)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_redactor_replaces_identifiers_but_keeps_settings():
    """Relationships survive, while private values and IDs are replaced."""

    redactor = module.Redactor()
    payload = {
        "id": "home-mac",
        "name": "My home",
        "place": {"lat": 1.2, "lon": 3.4, "city": "Rome"},
        "mail": "me@example.com",
        "access_token": "secret-token",
        "modules": [
            {
                "id": "module-mac",
                "module_name": "Boiler",
                "heating_curve_slope": 26,
                "boiler_error": ["maintenance"],
                "capabilities": [
                    {"name": "heating_curve", "available": True}
                ],
            }
        ],
        "linked_schedules": {"therm-id": "event-id"},
    }
    result = redactor.redact(payload)

    assert result["id"] == "id_1"
    assert result["name"] == "name_1"
    assert result["place"] == {
        "lat": "[redacted]",
        "lon": "[redacted]",
        "city": "[redacted]",
    }
    assert result["mail"] == "email_1"
    assert result["access_token"] == "[redacted]"
    assert result["modules"][0]["id"] == "id_2"
    assert result["modules"][0]["module_name"] == "name_2"
    assert result["modules"][0]["heating_curve_slope"] == 26
    assert result["modules"][0]["boiler_error"] == ["maintenance"]
    assert result["modules"][0]["capabilities"] == [
        {"name": "heating_curve", "available": True}
    ]
    assert result["linked_schedules"] == {"therm-id": "id_3"}


def test_find_measure_pairs_uses_gateway_thermostat_ids():
    """Only NAVAillant/NAThermVaillant pairs are used for getmeasure."""

    homes_data = {
        "body": {
            "homes": [
                {
                    "id": "home",
                    "modules": [
                        {"id": "gw", "type": "NAVaillant"},
                        {"id": "th", "type": "NAThermVaillant"},
                    ],
                }
            ]
        }
    }
    assert module.find_measure_pairs(homes_data) == [("gw", "th")]


def test_script_contains_no_write_endpoint():
    """The helper must remain read-only at the source level."""

    text = source.read_text(encoding="utf-8")
    for write_endpoint in (
        "changeheatingcurve",
        "changeheatingalgo",
        "changepidperiod",
        "setheatingsystem",
        "setconfigs",
        "sethomedata",
        "setstate",
        "setroommeasureoffset",
        "setthermmode",
        "switchhomeschedule",
        "changedevicebehavior",
        "setMinHeatingTime",
    ):
        assert write_endpoint not in text


def test_default_scope_is_read_only():
    """The default OAuth scope must not include write_thermostat."""

    parser = module.build_parser()
    args = parser.parse_args([])
    assert args.scope == "read_thermostat"
