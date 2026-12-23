"""Tests for the MiGo client extensions and their request shapes."""

from __future__ import annotations

import contextlib
import copy
import importlib.util
import json as jsonlib
import sys
import types
from datetime import timedelta
from pathlib import Path

import pytest
from httpx import AsyncClient, Request, Response
from vaillant_netatmo_api_ng import (
    NetworkTimeoutException,
    NonOkResponseException,
    RequestBackoffException,
    RequestClientException,
    RequestUnauthorizedException,
    TokenStore,
)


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
        # A fresh copy each time: the client merges into responses in place.
        return copy.deepcopy(self.responses.get(path, {"status": "ok", "body": {}}))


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
            return copy.deepcopy(self.detailed_response)
        return copy.deepcopy(self.responses.get(path, {"status": "ok", "body": {}}))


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


_BASE_HOMES = {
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
_DETAILED_HOMES = {
    "status": "ok",
    "body": {
        "homes": [{"id": "home", "modules": [{"id": "gateway", "heating_curve_slope": 5}]}]
    },
}
_GOOD_CONFIGS = {"status": "ok", "body": {"home": {"id": "home", "modules": []}}}


def _api_error(cls, status_code):
    request = Request("POST", "https://app.netatmo.net/")
    response = Response(status_code, request=request)
    response.elapsed = timedelta(0)
    return cls("error", request, response)


class ScriptedClient(FakeClient):
    """Fake client whose optional reads follow a per-path script."""

    def __init__(self, script):
        """Each script entry is a response dict or an exception to raise."""

        super().__init__({"api/homesdata": _BASE_HOMES})
        self.script = {key: list(value) for key, value in script.items()}

    async def _post(self, path, data=None, json=None):
        """Serve base homesdata; pop the next scripted result otherwise."""

        self.calls.append((path, data, json))
        key = "detailed" if isinstance(json, dict) and json.get("detailed_config") else path
        if key not in self.script:
            return copy.deepcopy(self.responses.get(path, {"status": "ok", "body": {}}))
        result = self.script[key].pop(0)
        if isinstance(result, Exception):
            raise result
        return copy.deepcopy(result)

    def count(self, key):
        """Return how many times a scripted read was requested."""

        return sum(
            1
            for path, _, json in self.calls
            if (key == "detailed" and isinstance(json, dict) and json.get("detailed_config"))
            or path == key
        )


async def test_detailed_homesdata_timeout_keeps_base_data(monkeypatch):
    """A timeout on the optional detailed read must not fail the refresh."""

    now = [1000.0]
    monkeypatch.setattr(migo_client.time, "monotonic", lambda: now[0])
    timeout = _api_error(NetworkTimeoutException, 504)
    client = ScriptedClient({"detailed": [timeout, _DETAILED_HOMES, timeout]})
    try:
        homes, raw_homes = await client.async_get_homes_data_with_raw()
        assert [home.id for home in homes] == ["home"]
        assert "heating_curve_slope" not in raw_homes[0]["modules"][0]

        _, raw_homes = await client.async_get_homes_data_with_raw()
        assert raw_homes[0]["modules"][0]["heating_curve_slope"] == 5

        # Once stale, a failed re-read keeps the last good detailed record.
        now[0] += migo_client.SETTINGS_MAX_AGE
        _, raw_homes = await client.async_get_homes_data_with_raw()
        assert raw_homes[0]["modules"][0]["heating_curve_slope"] == 5
        assert client.count("detailed") == 3
    finally:
        await _close(client)


async def test_getconfigs_application_error_is_not_cached(monkeypatch):
    """An HTTP 200 response carrying an error is raised, not cached as empty."""

    now = [1000.0]
    monkeypatch.setattr(migo_client.time, "monotonic", lambda: now[0])
    error_body = {"status": "ok", "error": {"code": 2, "message": "Invalid access"}}
    client = ScriptedClient(
        {
            "syncapi/v1/getconfigs": [
                error_body,
                {"status": "ok", "body": {}},
                _GOOD_CONFIGS,
                error_body,
            ]
        }
    )
    try:
        for _ in range(2):
            try:
                await client.async_get_home_config("home")
            except NonOkResponseException:
                pass
            else:
                raise AssertionError("invalid getconfigs response was accepted")
        assert await client.async_get_home_config("home") == _GOOD_CONFIGS["body"]
        assert client.count("syncapi/v1/getconfigs") == 3

        # Once stale, a failed re-read returns the last good data.
        now[0] += migo_client.SETTINGS_MAX_AGE
        assert await client.async_get_home_config("home") == _GOOD_CONFIGS["body"]
        assert client.count("syncapi/v1/getconfigs") == 4
    finally:
        await _close(client)


async def test_rate_limit_pauses_optional_reads_with_backoff(monkeypatch):
    """HTTP 429 pauses the optional reads, doubling the pause on each 429."""

    now = [1000.0]
    monkeypatch.setattr(migo_client.time, "monotonic", lambda: now[0])
    limited = _api_error(RequestBackoffException, 429)
    client = ScriptedClient(
        {
            "detailed": [limited, _api_error(RequestBackoffException, 429), _DETAILED_HOMES],
            "syncapi/v1/getconfigs": [_GOOD_CONFIGS],
            "syncapi/v1/getreadonlydevicestate": [],
        }
    )
    try:
        homes, _ = await client.async_get_homes_data_with_raw()
        assert [home.id for home in homes] == ["home"]
        try:
            await client.async_get_home_config("home")
        except NonOkResponseException:
            pass
        else:
            raise AssertionError("getconfigs ran during the backoff")
        assert await client.async_get_readonly_device_states() == []
        assert client.count("syncapi/v1/getconfigs") == 0
        assert client.count("syncapi/v1/getreadonlydevicestate") == 0

        now[0] += migo_client.RATE_LIMIT_BACKOFF
        await client.async_get_homes_data_with_raw()
        assert client.count("detailed") == 2
        now[0] += migo_client.RATE_LIMIT_BACKOFF
        await client.async_get_homes_data_with_raw()
        assert client.count("detailed") == 2  # second pause is twice as long

        now[0] += migo_client.RATE_LIMIT_BACKOFF
        _, raw_homes = await client.async_get_homes_data_with_raw()
        assert raw_homes[0]["modules"][0]["heating_curve_slope"] == 5
        assert await client.async_get_home_config("home") == _GOOD_CONFIGS["body"]
    finally:
        await _close(client)


async def test_rate_limit_on_get_fallback_starts_backoff(monkeypatch):
    """HTTP 405 on the POST, then 429 on the GET fallback, still pauses reads."""

    now = [1000.0]
    monkeypatch.setattr(migo_client.time, "monotonic", lambda: now[0])
    client = ScriptedClient(
        {
            "syncapi/v1/getreadonlydevicestate": [
                _api_error(RequestClientException, 405)
            ],
            "syncapi/v1/getconfigs": [_api_error(RequestClientException, 405)],
        }
    )
    gets = []

    async def get_sync(path, params=None):
        gets.append(path)
        raise _api_error(RequestBackoffException, 429)

    monkeypatch.setattr(client, "_get_sync", get_sync)
    try:
        for read in (
            client.async_get_readonly_device_states,
            lambda: client.async_get_home_config("home"),
        ):
            try:
                await read()
            except (RequestBackoffException, NonOkResponseException):
                pass
            else:
                raise AssertionError("rate-limited read returned data")
            assert client._rate_limited()
            client._backoff_until = 0.0
        assert gets == [
            "syncapi/v1/getreadonlydevicestate",
            "syncapi/v1/getconfigs",
        ]
    finally:
        await _close(client)


async def test_getconfigs_authentication_error_is_raised():
    """An authentication error is raised even when older settings are cached."""

    client = ScriptedClient(
        {"syncapi/v1/getconfigs": [_api_error(RequestUnauthorizedException, 401)]}
    )
    client._settings_cache[("configs", "home")] = (-1e9, _GOOD_CONFIGS["body"])
    try:
        try:
            await client.async_get_home_config("home")
        except RequestUnauthorizedException:
            pass
        else:
            raise AssertionError("authentication error was swallowed")
    finally:
        await _close(client)


def _invalid_json():
    return jsonlib.JSONDecodeError("Expecting value", "<html>", 0)


async def test_scripted_responses_do_not_leak_between_reads():
    """The base fixture is never changed by the detailed merge."""

    original = copy.deepcopy(_BASE_HOMES)
    client = ScriptedClient({"detailed": [_DETAILED_HOMES, _invalid_json()]})
    try:
        await client.async_get_homes_data_with_raw()
        assert original == _BASE_HOMES
    finally:
        await _close(client)


async def test_malformed_detailed_homesdata_keeps_base_data(monkeypatch):
    """Invalid JSON or non-list collections in the detailed read are ignored."""

    now = [1000.0]
    monkeypatch.setattr(migo_client.time, "monotonic", lambda: now[0])
    bad_rooms = {"status": "ok", "body": {"homes": [{"id": "home", "rooms": 1}]}}
    client = ScriptedClient({"detailed": [_invalid_json(), bad_rooms]})
    try:
        for _ in range(2):
            homes, raw_homes = await client.async_get_homes_data_with_raw()
            assert [home.id for home in homes] == ["home"]
            assert "rooms" not in raw_homes[0]
            assert "heating_curve_slope" not in raw_homes[0]["modules"][0]
        assert client.count("detailed") == 2
    finally:
        await _close(client)


async def test_malformed_getconfigs_is_rejected_and_last_good_kept(monkeypatch):
    """Invalid JSON, bad collections, empty or foreign homes are not cached."""

    now = [1000.0]
    monkeypatch.setattr(migo_client.time, "monotonic", lambda: now[0])
    sparse = {"status": "ok", "body": {"home": {"id": "home", "rooms": []}}}
    client = ScriptedClient(
        {
            "syncapi/v1/getconfigs": [
                {"status": "ok", "body": {"home": {"id": "home", "modules": 1}}},
                {"status": "ok", "body": {"home": {}}},
                sparse,
                _invalid_json(),
                {"status": "ok", "body": {"home": {"id": "other", "modules": []}}},
                {"status": "ok", "body": {"home": {"id": "home", "rooms": "x"}}},
            ]
        }
    )
    try:
        for _ in range(2):
            try:
                await client.async_get_home_config("home")
            except NonOkResponseException:
                pass
            else:
                raise AssertionError("malformed getconfigs response was accepted")
        assert await client.async_get_home_config("home") == sparse["body"]

        for _ in range(3):
            now[0] += migo_client.SETTINGS_MAX_AGE
            assert await client.async_get_home_config("home") == sparse["body"]
        assert client.count("syncapi/v1/getconfigs") == 6
    finally:
        await _close(client)


async def test_malformed_readonly_state_raises_handled_error():
    """A JSON list instead of an object is reported as an invalid response."""

    client = ScriptedClient({"syncapi/v1/getreadonlydevicestate": [[{"id": "gateway"}]]})
    try:
        try:
            await client.async_get_readonly_device_states()
        except NonOkResponseException:
            pass
        else:
            raise AssertionError("malformed read-only state was accepted")
    finally:
        await _close(client)


async def test_backoff_resets_after_success_and_caps_at_sixty_minutes(monkeypatch):
    """Any good optional read resets the pause; repeated 429s cap at 60 min."""

    now = [1000.0]
    monkeypatch.setattr(migo_client.time, "monotonic", lambda: now[0])
    readonly = "syncapi/v1/getreadonlydevicestate"
    client = ScriptedClient(
        {readonly: [_api_error(RequestBackoffException, 429), _GOOD_CONFIGS]
         + [_api_error(RequestBackoffException, 429) for _ in range(7)]}
    )

    async def read():
        with contextlib.suppress(RequestBackoffException):
            await client.async_get_readonly_device_states()
        return client._backoff_until - now[0]

    try:
        assert await read() == migo_client.RATE_LIMIT_BACKOFF
        now[0] = client._backoff_until
        await read()  # success resets the delay
        assert await read() == migo_client.RATE_LIMIT_BACKOFF
        pauses = []
        for _ in range(6):
            now[0] = client._backoff_until
            pauses.append(await read())
        assert pauses == [600, 1200, 2400, 3600, 3600, 3600]
    finally:
        await _close(client)


_READONLY = "syncapi/v1/getreadonlydevicestate"


async def _rate_limited_client(monkeypatch, responses):
    """Return a client paused once by HTTP 429, then serving the responses."""

    now = [1000.0]
    monkeypatch.setattr(migo_client.time, "monotonic", lambda: now[0])
    client = ScriptedClient(
        {_READONLY: [_api_error(RequestBackoffException, 429), *responses]}
    )
    with contextlib.suppress(RequestBackoffException):
        await client.async_get_readonly_device_states()
    assert client._backoff_delay == migo_client.RATE_LIMIT_BACKOFF
    now[0] = client._backoff_until
    return client


@pytest.mark.parametrize(
    "response",
    [
        {"status": "error", "error": {"code": 2}},
        {"status": "ok", "body": {"modules": {}}},
        {"status": "error", "body": {"modules": [{"id": "test"}]}},
        {"status": "ok", "errors": [{"code": 2}], "body": {"modules": []}},
        {"status": "ok", "body": {"data": {"modules": "x"}}},
    ],
    ids=[
        "application_error",
        "invalid_module_collection",
        "error_status_with_modules",
        "errors_list",
        "invalid_nested_modules",
    ],
)
async def test_readonly_invalid_response_keeps_backoff(monkeypatch, response):
    """An invalid response is rejected, returns no modules and keeps the delay."""

    client = await _rate_limited_client(monkeypatch, [response])
    try:
        with pytest.raises(NonOkResponseException):
            await client.async_get_readonly_device_states()
        assert client._backoff_delay == migo_client.RATE_LIMIT_BACKOFF
    finally:
        await _close(client)


async def test_readonly_valid_response_resets_backoff(monkeypatch):
    """Valid shapes, an empty module list included, succeed and reset the delay."""

    client = await _rate_limited_client(
        monkeypatch,
        [
            {"status": "ok", "body": {"modules": []}},
            {"status": "ok", "body": {"data": {"modules": [{"id": "gateway"}]}}},
            {"status": "ok", "body": [{"id": "gateway"}, "noise"]},
        ],
    )
    try:
        assert await client.async_get_readonly_device_states() == []
        assert client._backoff_delay == 0.0
        assert await client.async_get_readonly_device_states() == [{"id": "gateway"}]
        assert await client.async_get_readonly_device_states() == [{"id": "gateway"}]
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
