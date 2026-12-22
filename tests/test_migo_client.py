"""Tests for the MiGo client extensions and their request shapes."""

from __future__ import annotations

import importlib.util
import sys
import types
from datetime import timedelta
from pathlib import Path

from httpx import AsyncClient, Request, Response
from vaillant_netatmo_api_ng import RequestClientException, TokenStore


def _load_modules():
    """Load the integration's MiGo modules without importing Home Assistant."""

    package_name = "vaillant_migo_testpkg"
    if package_name in sys.modules:
        return sys.modules[package_name].migo_client

    package_dir = (
        Path(__file__).resolve().parents[1]
        / "custom_components"
        / "vaillant_vsmart_ng"
    )
    package = types.ModuleType(package_name)
    package.__path__ = [str(package_dir)]
    sys.modules[package_name] = package
    modules = {}
    for name in ("migo_features", "migo_client"):
        spec = importlib.util.spec_from_file_location(
            f"{package_name}.{name}", package_dir / f"{name}.py"
        )
        loaded = importlib.util.module_from_spec(spec)
        sys.modules[f"{package_name}.{name}"] = loaded
        spec.loader.exec_module(loaded)
        modules[name] = loaded
    package.migo_client = modules["migo_client"]
    return modules["migo_client"]


migo_client = _load_modules()
MigoThermostatClient = migo_client.MigoThermostatClient


class FakeClient(MigoThermostatClient):
    """MiGo client whose transport is replaced by a call recorder."""

    def __init__(self, responses=None):
        """Initialize with no real HTTP transport."""

        super().__init__(
            AsyncClient(trust_env=False),
            TokenStore("client", "secret", None, None),
        )
        self.calls = []
        self.responses = responses or {}

    async def _post(self, path, data=None, json=None):
        """Record a call and return the canned response."""

        self.calls.append((path, data, json))
        return self.responses.get(path, {"status": "ok", "body": {}})


async def _close(client):
    """Close the helper HTTP client."""

    await client._client.aclose()


async def test_get_configs_and_readonly_states_unwrap_body():
    """Both settings sources merge at the coordinator, not in the client."""

    client = FakeClient(
        {
            "syncapi/v1/getconfigs": {
                "status": "ok",
                "body": {"home": {"id": "home", "modules": []}},
            },
            "syncapi/v1/getreadonlydevicestate": {
                "status": "ok",
                "body": {"modules": [{"id": "gateway"}]},
            },
        }
    )
    try:
        config = await client.async_get_home_config("home")
        states = await client.async_get_readonly_device_states()
    finally:
        await _close(client)

    assert config == {"home": {"id": "home", "modules": []}}
    assert states == [{"id": "gateway"}]
    assert client.calls == [
        ("syncapi/v1/getconfigs", None, {"home_id": "home"}),
        ("syncapi/v1/getreadonlydevicestate", None, {}),
    ]


async def test_homes_snapshot_keeps_home_level_settings():
    """Raw homesdata keeps fields the upstream Home model discards."""

    client = FakeClient(
        {
            "api/homesdata": {
                "status": "ok",
                "body": {
                    "homes": [
                        {
                            "id": "home",
                            "name": "Home",
                            "rooms": [{"id": "room", "name": "Living"}],
                            "anticipation": True,
                            "therm_heating_type": "radiator",
                            "therm_setpoint_default_duration": 120,
                        }
                    ]
                },
            }
        }
    )
    try:
        homes, raw_homes = await client.async_get_homes_data_with_raw()
    finally:
        await _close(client)

    assert [home.id for home in homes] == ["home"]
    assert raw_homes[0]["anticipation"] is True
    assert raw_homes[0]["therm_heating_type"] == "radiator"
    assert raw_homes[0]["therm_setpoint_default_duration"] == 120


class DetailedFakeClient(FakeClient):
    """Fake client serving a separate detailed homesdata response."""

    def __init__(self, responses, detailed_response):
        """Store the detailed response returned for detailed_config calls."""

        super().__init__(responses)
        self.detailed_response = detailed_response

    async def _post(self, path, data=None, json=None):
        """Return the detailed response when requested, otherwise base data."""

        self.calls.append((path, data, json))
        if (
            path == "api/homesdata"
            and isinstance(json, dict)
            and json.get("detailed_config")
        ):
            return self.detailed_response
        return self.responses.get(path, {"status": "ok", "body": {}})


async def test_homes_snapshot_merges_detailed_config():
    """The per-home detailed_config request supplies the heating settings."""

    base_response = {
        "status": "ok",
        "body": {
            "homes": [
                {
                    "id": "home",
                    "name": "Home",
                    "modules": [{"id": "gateway", "type": "NAVaillant"}],
                }
            ]
        },
    }
    detailed_response = {
        "status": "ok",
        "body": {
            "homes": [
                {
                    "id": "home",
                    "therm_heating_type": "radiator",
                    "modules": [
                        {
                            "id": "gateway",
                            "type": "NAVaillant",
                            "heating_curve_slope": 5,
                            "therm_heating_algorithm": "pid_algo",
                            "pid_algo_period": 32,
                        }
                    ],
                }
            ]
        },
    }
    client = DetailedFakeClient(
        {"api/homesdata": base_response}, detailed_response
    )
    try:
        homes, raw_homes = await client.async_get_homes_data_with_raw()
    finally:
        await _close(client)

    assert [home.id for home in homes] == ["home"]
    assert raw_homes[0]["therm_heating_type"] == "radiator"
    assert raw_homes[0]["modules"][0]["heating_curve_slope"] == 5
    assert raw_homes[0]["modules"][0]["therm_heating_algorithm"] == "pid_algo"
    assert raw_homes[0]["modules"][0]["pid_algo_period"] == 32
    assert any(
        call[2] == {"home_id": "home", "detailed_config": True}
        for call in client.calls
    )


async def test_settings_reads_are_cached_between_refreshes(monkeypatch):
    """Detailed homesdata and getconfigs are re-read only when stale or invalidated."""

    now = [1000.0]
    monkeypatch.setattr(migo_client.time, "monotonic", lambda: now[0])
    base_response = {
        "status": "ok",
        "body": {
            "homes": [
                {
                    "id": "home",
                    "therm_mode": "schedule",
                    "modules": [{"id": "gateway", "type": "NAVaillant"}],
                }
            ]
        },
    }
    detailed_response = {
        "status": "ok",
        "body": {
            "homes": [
                {
                    "id": "home",
                    "therm_mode": "away",
                    "therm_heating_type": "radiator",
                    "modules": [{"id": "gateway", "heating_curve_slope": 5}],
                }
            ]
        },
    }
    client = DetailedFakeClient(
        {
            "api/homesdata": base_response,
            "syncapi/v1/getconfigs": {"status": "ok", "body": {"home": {"id": "home"}}},
        },
        detailed_response,
    )

    def counts():
        detailed = sum(
            1 for call in client.calls if isinstance(call[2], dict) and call[2].get("detailed_config")
        )
        configs = sum(1 for call in client.calls if call[0] == "syncapi/v1/getconfigs")
        return detailed, configs

    try:
        for _ in range(3):
            _, raw_homes = await client.async_get_homes_data_with_raw()
            await client.async_get_home_config("home")
        assert counts() == (1, 1)
        # Fresh base data wins over the cached detailed record.
        assert raw_homes[0]["therm_mode"] == "schedule"
        assert raw_homes[0]["therm_heating_type"] == "radiator"
        assert raw_homes[0]["modules"][0]["heating_curve_slope"] == 5

        now[0] += migo_client.SETTINGS_MAX_AGE
        await client.async_get_homes_data_with_raw()
        await client.async_get_home_config("home")
        assert counts() == (2, 2)

        client.invalidate_settings()
        await client.async_get_homes_data_with_raw()
        await client.async_get_home_config("home")
        assert counts() == (3, 3)
    finally:
        await _close(client)


async def test_homestatus_extracts_heating_power_request():
    """The same homestatus response yields the validated snapshot and power."""

    client = FakeClient(
        {
            "syncapi/v1/homestatus": {
                "status": "ok",
                "body": {
                    "home": {
                        "id": "home",
                        "rooms": [
                            {
                                "id": "room",
                                "therm_measured_temperature": 20.5,
                                "therm_setpoint_temperature": 21.0,
                                "therm_setpoint_mode": "manual",
                                "heating_power_request": 37,
                                "reachable": True,
                            }
                        ],
                        "modules": [],
                    }
                },
            }
        }
    )
    try:
        snapshot, power = await client.async_get_home_status_with_power("home")
    finally:
        await _close(client)

    assert snapshot.rooms["room"].measured_temperature == 20.5
    assert power == {"room": 37.0}


async def test_homestatus_details_include_raw_rooms_and_modules():
    """One homestatus request feeds climate and diagnostics entities."""

    client = FakeClient(
        {
            "syncapi/v1/homestatus": {
                "status": "ok",
                "body": {
                    "home": {
                        "id": "home",
                        "rooms": [
                            {
                                "id": "room",
                                "therm_measured_temperature": 20.5,
                                "therm_setpoint_temperature": 21.0,
                                "therm_setpoint_mode": "manual",
                                "heating_power_request": 37,
                                "humidity": 55,
                                "reachable": True,
                            }
                        ],
                        "modules": [
                            {
                                "id": "gateway",
                                "boiler_error": ["maintenance"],
                                "ebus_error": False,
                            }
                        ],
                    }
                },
            }
        }
    )
    try:
        snapshot, power, rooms, modules = (
            await client.async_get_home_status_details("home")
        )
    finally:
        await _close(client)

    assert snapshot.rooms["room"].setpoint_mode == "manual"
    assert power == {"room": 37.0}
    assert rooms["room"]["humidity"] == 55
    assert modules["gateway"]["boiler_error"] == ["maintenance"]


def test_app_identifier_mapping():
    """A MiGo (sdbg) client id selects the MiGo app identifier."""

    assert migo_client.app_identifier_for_client(
        "example_client_sdbg"
    ) == "app_thermostat_sdbg"
    assert migo_client.app_identifier_for_client(
        "example_client_vaillant"
    ) == "app_thermostat_vaillant"
    assert migo_client.app_identifier_for_client(None) == "app_thermostat_vaillant"


class FallbackClient(FakeClient):
    """Client whose POST returns 405 and whose GET returns a config body."""

    def __init__(self):
        """Initialize the fallback recorder."""

        super().__init__()
        self.get_calls = []

    async def _post(self, path, data=None, json=None):
        """Reject POST with HTTP 405."""

        request = Request("POST", f"https://app.netatmo.net/{path}")
        response = Response(405, request=request)
        response._elapsed = timedelta(0)
        raise RequestClientException(
            "method not allowed",
            request,
            response,
        )

    async def _get_sync(self, path, params=None):
        """Record the fallback GET."""

        self.get_calls.append((path, params))
        return {"status": "ok", "body": {"home": {"id": "home"}}}


async def test_getconfigs_falls_back_to_get_on_405():
    """Sync reads retry with GET when POST is not allowed."""

    client = FallbackClient()
    try:
        config = await client.async_get_home_config("home")
    finally:
        await _close(client)

    assert config == {"home": {"id": "home"}}
    assert client.get_calls == [("syncapi/v1/getconfigs", {"home_id": "home"})]
