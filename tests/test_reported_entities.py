"""Refreshes and entities for the reported fields, through the real library client.

Only the HTTP transport is replaced, so requests, parsing and error handling are real.
"""

from datetime import timedelta
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from homeassistant.exceptions import ConfigEntryAuthFailed
import httpx
import pytest
from vaillant_netatmo_api_ng import (
    MIGO_PROFILE,
    VAILLANT_PROFILE,
    ThermostatClient,
    Token,
    TokenStore,
)

import custom_components.vaillant_vsmart_ng as integration
from custom_components.vaillant_vsmart_ng import binary_sensor, sensor
from custom_components.vaillant_vsmart_ng.climate import VaillantClimate
from custom_components.vaillant_vsmart_ng.const import DOMAIN
from custom_components.vaillant_vsmart_ng.entity import VaillantCoordinator

GATEWAY = "gateway"
THERMOSTAT = "thermostat"


def all_week_dhw(enabled):
    """Return an event schedule with one hot water slot for the whole week."""

    return {
        "id": "event",
        "type": "event",
        "selected": True,
        "timetable": [{"m_offset": 0, "zone_id": 0}],
        "zones": [{"id": 0, "modules": [{"id": GATEWAY, "dhw_enabled": enabled}]}],
    }


# Always reported by the legacy data, whatever homestatus says.
LEGACY = {
    f"{GATEWAY}_firmware",
    f"{THERMOSTAT}_firmware",
    f"{THERMOSTAT}_room_temperature",
    f"{THERMOSTAT}_boiler_status",
}
MIGO_ONLY = {f"{GATEWAY}_boiler_mode", f"{GATEWAY}_away_mode", f"{GATEWAY}_dhw_schedule"}


class Cloud:
    """A fake cloud; tests edit home, gateway, thermostat and room between refreshes."""

    def __init__(self):
        """Start with an idle boiler and every field seen on the tested accounts."""

        self.requests = []
        self.status_code = 200
        self.home = {"therm_mode": "schedule", "schedules": [all_week_dhw(True)]}
        self.gateway = {
            "water_pressure": 1.4,
            "wifi_strength": 60,
            "firmware_revision": 200,
            "boiler_error": [],
            "ebus_error": False,
            "reachable": True,
        }
        self.thermostat = {
            "battery_percent": 47,
            "battery_state": "high",
            "rf_strength": 0,
            "firmware_revision": 78,
            "boiler_status": False,
            "reachable": True,
        }
        self.room = {
            "reachable": True,
            "therm_measured_temperature": 19.5,
            "therm_setpoint_temperature": 20,
            "therm_setpoint_mode": "home",
        }

    async def handle(self, request):
        """Answer one request."""

        path = request.url.path.rsplit("/", 1)[-1]
        self.requests.append((path, request.content))
        status_code = 200
        body = []
        if path == "homesdata":
            rooms = [{"id": "room", "module_ids": [THERMOSTAT]}]
            body = {"homes": [{"id": "home", "rooms": rooms, **self.home}]}
        elif path == "getthermostatsdata":
            module = {
                "_id": THERMOSTAT,
                "type": "NAThermVaillant",
                "module_name": "Thermostat",
                "firmware": 77,
                "battery_percent": 48,
                "boiler_status": True,
                "measured": {"temperature": 21.0},
            }
            device = {
                "_id": GATEWAY,
                "type": "NAVaillant",
                "station_name": "Boiler",
                "firmware": 199,
                "system_mode": "winter",
                "modules": [module],
            }
            body = {"devices": [device]}
        elif path == "homestatus":
            status_code = self.status_code
            modules = [
                {"id": GATEWAY, **self.gateway},
                {"id": THERMOSTAT, **self.thermostat},
            ]
            body = {
                "home": {
                    "id": "home",
                    "rooms": [{"id": "room", **self.room}],
                    "modules": modules,
                }
            }
        response = httpx.Response(status_code, json={"status": "ok", "body": body})
        response.elapsed = timedelta(0)
        return response


class Setup:
    """A coordinator with the entities that the sensor platforms added to it."""

    def __init__(self, hass, cloud, profile):
        """Build the coordinator around a real client."""

        token = Token({"access_token": "a", "refresh_token": "r", "expires_at": ""})
        self.client = ThermostatClient(
            httpx.AsyncClient(transport=httpx.MockTransport(cloud.handle)),
            TokenStore("client", "secret", token, lambda _token: None),
            profile=profile,
        )
        self.hass = hass
        self.coordinator = VaillantCoordinator(hass, self.client)
        self.entities = {}
        self.unload = []

    async def start(self):
        """Refresh once and set up both platforms."""

        await self.coordinator.async_refresh()
        self.hass.data.setdefault(DOMAIN, {})["entry"] = self.coordinator
        entry = SimpleNamespace(entry_id="entry", async_on_unload=self.unload.append)
        for platform in (sensor, binary_sensor):
            await platform.async_setup_entry(self.hass, entry, self.add)
        return self

    def add(self, entities):
        """Collect entities, refusing a unique ID that is added twice."""

        for entity in entities:
            key = (entity.platform_name, entity.unique_id)
            assert key not in self.entities
            self.entities[key] = entity

    def ids(self):
        """Return the unique IDs of the entities that depend on a reported field."""

        return {
            unique_id
            for (_, unique_id), entity in self.entities.items()
            if hasattr(entity, "reported_value")
        }

    def get(self, unique_id):
        """Return one of those entities."""

        return next(
            entity
            for (_, key), entity in self.entities.items()
            if key == unique_id and hasattr(entity, "reported_value")
        )

    async def close(self):
        """Stop the scheduled refresh and close the client."""

        for unload in self.unload:
            unload()
        await self.client._client.aclose()


@pytest.fixture(autouse=True)
def platform_names(monkeypatch):
    """Give entities the platform domain they would get from Home Assistant."""

    monkeypatch.setattr(sensor.SensorEntity, "platform_name", "sensor", raising=False)
    monkeypatch.setattr(
        binary_sensor.BinarySensorEntity, "platform_name", "binary_sensor", raising=False
    )


async def start(hass, cloud, profile=VAILLANT_PROFILE):
    """Refresh once and set up the platforms."""

    return await Setup(hass, cloud, profile).start()


async def test_both_ecosystems_get_the_reported_fields_without_extra_requests(hass):
    """Both accounts share the entities; MiGo adds the ones only checked there."""

    ids = {}
    for profile in (VAILLANT_PROFILE, MIGO_PROFILE):
        cloud = Cloud()
        setup = await start(hass, cloud, profile)
        ids[profile] = setup.ids()

        paths = [path for path, _ in cloud.requests if path != "getmeasure"]
        assert paths == ["homesdata", "getthermostatsdata", "homestatus"]
        assert json.loads(cloud.requests[0][1])["app_identifier"] == profile.app_identifier
        await setup.close()

    assert ids[VAILLANT_PROFILE] == LEGACY | {
        f"{GATEWAY}_water_pressure",
        f"{GATEWAY}_wifi_strength",
        f"{GATEWAY}_boiler_error",
        f"{GATEWAY}_maintenance",
        f"{GATEWAY}_water_pressure_low",
        f"{GATEWAY}_internal_error",
        f"{GATEWAY}_ebus_error",
        f"{GATEWAY}_gateway_reachable",
        f"{THERMOSTAT}_battery_state",
        f"{THERMOSTAT}_rf_strength",
        f"{THERMOSTAT}_reachable",
    }
    assert ids[MIGO_PROFILE] == ids[VAILLANT_PROFILE] | MIGO_ONLY


async def test_zero_and_false_are_reported_values(hass):
    """0 and False create the entity and are shown as they are."""

    cloud = Cloud()
    cloud.gateway["water_pressure"] = 0
    cloud.room.update(heating_power_request=0, humidity=0)
    setup = await start(hass, cloud)

    assert setup.get(f"{GATEWAY}_water_pressure").native_value == 0
    assert setup.get(f"{THERMOSTAT}_rf_strength").native_value == 0
    assert setup.get(f"{THERMOSTAT}_heating_power_request").native_value == 0
    assert setup.get(f"{THERMOSTAT}_room_humidity").native_value == 0
    assert setup.get(f"{GATEWAY}_ebus_error").is_on is False
    assert setup.get(f"{GATEWAY}_boiler_error").is_on is False
    await setup.close()


async def test_invalid_values_create_no_entity(hass):
    """A field of another type counts as not reported."""

    cloud = Cloud()
    cloud.gateway.update(water_pressure="1.4", ebus_error=0, boiler_error="none")
    cloud.thermostat.update(rf_strength=True, battery_state=None)
    setup = await start(hass, cloud)

    for unique_id in ("water_pressure", "ebus_error", "boiler_error", "maintenance"):
        assert f"{GATEWAY}_{unique_id}" not in setup.ids()
    assert f"{THERMOSTAT}_rf_strength" not in setup.ids()
    assert f"{THERMOSTAT}_battery_state" not in setup.ids()
    await setup.close()


async def test_field_reported_later_adds_its_entity_once(hass):
    """An entity appears at the first refresh that reports its field, without a reload."""

    cloud = Cloud()
    setup = await start(hass, cloud)
    unique_id = f"{THERMOSTAT}_heating_power_request"
    assert unique_id not in setup.ids()

    cloud.room["heating_power_request"] = 35
    await setup.coordinator.async_refresh()
    assert setup.get(unique_id).native_value == 35

    cloud.room["heating_power_request"] = 40
    await setup.coordinator.async_refresh()  # add() fails on a duplicate.
    assert setup.get(unique_id).native_value == 40
    await setup.close()


async def test_homestatus_failing_at_start_is_recovered(hass):
    """The first refresh may miss homestatus; its entities follow at a later one."""

    cloud = Cloud()
    cloud.status_code = 429
    setup = await start(hass, cloud, MIGO_PROFILE)
    assert setup.ids() == LEGACY | {f"{GATEWAY}_away_mode", f"{GATEWAY}_dhw_schedule"}

    cloud.status_code = 200
    await setup.coordinator.async_refresh()
    assert f"{GATEWAY}_water_pressure" in setup.ids()
    assert f"{GATEWAY}_boiler_mode" in setup.ids()
    await setup.close()


async def test_outage_missing_field_and_recovery_are_distinguished(hass):
    """Unreadable homestatus is unavailable; a missing field is unknown; both recover."""

    cloud = Cloud()
    setup = await start(hass, cloud, MIGO_PROFILE)
    count = len(setup.entities)
    pressure = setup.get(f"{GATEWAY}_water_pressure")
    error = setup.get(f"{GATEWAY}_boiler_error")
    mode = setup.get(f"{GATEWAY}_boiler_mode")
    room_temperature = setup.get(f"{THERMOSTAT}_room_temperature")
    status = setup.get(f"{THERMOSTAT}_boiler_status")

    cloud.status_code = 429
    await setup.coordinator.async_refresh()
    assert not pressure.available
    assert not error.available
    assert not mode.available
    # These keep their legacy fallback, like the climate entity.
    assert room_temperature.available and room_temperature.native_value == 21.0
    assert status.available and status.is_on is True

    cloud.status_code = 200
    del cloud.gateway["water_pressure"], cloud.gateway["boiler_error"]
    await setup.coordinator.async_refresh()
    assert pressure.available and pressure.native_value is None
    assert error.available and error.is_on is None
    assert error.extra_state_attributes == {"errors": None}

    cloud.gateway.update(water_pressure=1.5, boiler_error=["maintenance"])
    await setup.coordinator.async_refresh()
    assert pressure.available and pressure.native_value == 1.5
    assert error.is_on is True
    assert error.extra_state_attributes == {"errors": ["maintenance"]}
    assert setup.get(f"{GATEWAY}_maintenance").is_on is True
    assert setup.get(f"{GATEWAY}_water_pressure_low").is_on is False
    assert len(setup.entities) == count
    await setup.close()


async def test_homestatus_wins_over_stale_legacy_data(hass):
    """The boiler stopped in homestatus while getthermostatsdata still says heating."""

    setup = await start(hass, Cloud())

    assert setup.get(f"{THERMOSTAT}_boiler_status").is_on is False
    assert setup.get(f"{THERMOSTAT}_room_temperature").native_value == 19.5
    climate = VaillantClimate(setup.coordinator, GATEWAY, THERMOSTAT)
    assert climate.native_current_temperature == 19.5
    assert climate.hvac_action == "idle"
    # The existing battery sensor keeps its source.
    assert setup.entities[("sensor", THERMOSTAT)].native_value == 48
    assert setup.get(f"{GATEWAY}_firmware").native_value == "200"
    await setup.close()


async def test_unreachable_room_does_not_report_old_room_values(hass):
    """Room values of an unreachable room are not used."""

    cloud = Cloud()
    cloud.room.update(humidity=45, heating_power_request=20)
    setup = await start(hass, cloud)
    humidity = setup.get(f"{THERMOSTAT}_room_humidity")
    assert humidity.native_value == 45

    cloud.room["reachable"] = False
    await setup.coordinator.async_refresh()
    assert humidity.available and humidity.native_value is None
    await setup.close()


async def test_signal_strengths_have_no_unit(hass):
    """The unit of the signal strengths is not verified, so none is claimed."""

    setup = await start(hass, Cloud())
    for unique_id in (f"{GATEWAY}_wifi_strength", f"{THERMOSTAT}_rf_strength"):
        assert setup.get(unique_id).native_unit_of_measurement is None
    await setup.close()


@pytest.mark.parametrize(
    ("home_mode", "room_mode", "boiler_mode", "away", "hot_water"),
    [
        ("schedule", "home", "normal", False, True),
        ("schedule", "hg", "dhw_only", False, True),
        ("hg", "hg", "frost_guard", False, True),
        ("away", "away", "normal", True, False),
    ],
)
async def test_migo_home_state(hass, home_mode, room_mode, boiler_mode, away, hot_water):
    """The MiGo-only entities follow the home mode, room mode and event schedule."""

    cloud = Cloud()
    cloud.home["therm_mode"] = home_mode
    cloud.room["therm_setpoint_mode"] = room_mode
    setup = await start(hass, cloud, MIGO_PROFILE)

    mode = setup.get(f"{GATEWAY}_boiler_mode")
    assert mode.native_value == boiler_mode
    assert mode.native_value in mode.options
    assert setup.get(f"{GATEWAY}_away_mode").is_on is away
    assert setup.get(f"{GATEWAY}_dhw_schedule").is_on is hot_water
    await setup.close()


@pytest.mark.parametrize(
    ("scheduled", "home_mode", "expected"),
    [
        (True, "schedule", True),
        (True, "away", False),
        (True, None, None),
        (False, "schedule", False),
        (False, "away", False),
        (False, None, False),
    ],
)
async def test_migo_scheduled_hot_water(hass, scheduled, home_mode, expected):
    """Without the home mode, an active slot is undetermined and an inactive one is off."""

    cloud = Cloud()
    cloud.home["schedules"] = [all_week_dhw(scheduled)]
    if home_mode is None:
        del cloud.home["therm_mode"]
    else:
        cloud.home["therm_mode"] = home_mode
    setup = await start(hass, cloud, MIGO_PROFILE)

    unique_id = f"{GATEWAY}_dhw_schedule"
    if expected is None:
        assert unique_id not in setup.ids()
    else:
        assert setup.get(unique_id).is_on is expected
    await setup.close()


async def test_migo_scheduled_hot_water_waits_for_the_home_mode_and_recovers(hass):
    """Not created while undetermined; later unknown, and back when the mode returns."""

    cloud = Cloud()
    del cloud.home["therm_mode"]
    setup = await start(hass, cloud, MIGO_PROFILE)
    unique_id = f"{GATEWAY}_dhw_schedule"
    assert unique_id not in setup.ids()

    cloud.home["therm_mode"] = "schedule"
    await setup.coordinator.async_refresh()
    hot_water = setup.get(unique_id)
    assert hot_water.available and hot_water.is_on is True
    count = len(setup.entities)

    del cloud.home["therm_mode"]
    await setup.coordinator.async_refresh()
    assert hot_water.available and hot_water.is_on is None
    assert hot_water.state is None  # Home Assistant shows it as unknown.

    cloud.home["therm_mode"] = "away"
    await setup.coordinator.async_refresh()
    assert hot_water.available and hot_water.is_on is False

    cloud.home["therm_mode"] = "schedule"
    await setup.coordinator.async_refresh()
    assert hot_water.available and hot_water.is_on is True
    assert len(setup.entities) == count
    await setup.close()


@pytest.mark.parametrize("room_mode", [None, "", 1])
@pytest.mark.parametrize(
    ("home_mode", "expected"),
    [("schedule", None), ("away", None), ("hg", "frost_guard"), (None, None)],
)
async def test_migo_boiler_mode_without_a_room_mode(hass, home_mode, room_mode, expected):
    """Only the home-level frost guard is certain when no room reports a valid mode."""

    cloud = Cloud()
    cloud.home["therm_mode"] = home_mode
    if room_mode is None:
        del cloud.room["therm_setpoint_mode"]
    else:
        cloud.room["therm_setpoint_mode"] = room_mode
    setup = await start(hass, cloud, MIGO_PROFILE)

    unique_id = f"{GATEWAY}_boiler_mode"
    if expected is None:
        assert unique_id not in setup.ids()
    else:
        assert setup.get(unique_id).native_value == expected
    await setup.close()


async def test_migo_boiler_mode_waits_for_a_room_mode_and_recovers(hass):
    """Not created while undetermined; later unknown, and back when a mode returns."""

    cloud = Cloud()
    del cloud.room["therm_setpoint_mode"]
    setup = await start(hass, cloud, MIGO_PROFILE)
    unique_id = f"{GATEWAY}_boiler_mode"
    assert unique_id not in setup.ids()

    cloud.room["therm_setpoint_mode"] = "home"
    await setup.coordinator.async_refresh()
    mode = setup.get(unique_id)
    assert mode.available and mode.native_value == "normal"
    count = len(setup.entities)

    del cloud.room["therm_setpoint_mode"]
    await setup.coordinator.async_refresh()
    assert mode.available and mode.native_value is None

    cloud.home["therm_mode"] = "hg"
    await setup.coordinator.async_refresh()
    assert mode.available and mode.native_value == "frost_guard"

    cloud.home["therm_mode"] = "schedule"
    cloud.room["therm_setpoint_mode"] = "hg"
    await setup.coordinator.async_refresh()
    assert mode.available and mode.native_value == "dhw_only"
    assert len(setup.entities) == count
    await setup.close()


async def test_migo_home_without_mode_or_event_schedule(hass):
    """The MiGo-only entities need their fields too."""

    cloud = Cloud()
    cloud.home = {"schedules": [{"id": "therm", "type": "therm", "selected": True}]}
    setup = await start(hass, cloud, MIGO_PROFILE)
    assert not setup.ids() & MIGO_ONLY
    await setup.close()


async def test_expired_login_starts_reauthentication(hass):
    """A rejected homesdata request still asks for a new login."""

    cloud = Cloud()
    setup = Setup(hass, cloud, MIGO_PROFILE)

    async def unauthorized(request):
        response = httpx.Response(401, json={})
        response.elapsed = timedelta(0)
        return response

    setup.client._client._transport = httpx.MockTransport(unauthorized)
    with pytest.raises(ConfigEntryAuthFailed):
        await setup.coordinator._update_method()
    await setup.close()


@pytest.mark.parametrize(
    ("client_id", "profile"),
    [("example_vaillant", VAILLANT_PROFILE), ("example_sdbg", MIGO_PROFILE)],
)
async def test_setup_entry_selects_the_profile(hass, monkeypatch, client_id, profile):
    """Every account uses ThermostatClient, with the profile of its client ID."""

    created = []

    def fake_coordinator(_hass, client):
        created.append(client)
        coordinator = MagicMock()
        coordinator.async_config_entry_first_refresh = AsyncMock()
        coordinator.data.devices.values.return_value = []
        return coordinator

    monkeypatch.setattr(integration, "VaillantCoordinator", fake_coordinator)
    monkeypatch.setattr(integration, "async_register_gateways", MagicMock())
    monkeypatch.setattr(integration.Token, "deserialize", MagicMock())
    monkeypatch.setattr(
        hass, "config_entries", SimpleNamespace(async_forward_entry_setups=AsyncMock())
    )
    hass.data.setdefault(DOMAIN, {})
    entry = SimpleNamespace(
        entry_id=client_id,
        data={"client_id": client_id, "client_secret": "x", "token": "{}"},
    )

    assert await integration.async_setup_entry(hass, entry)
    assert type(created[0]) is ThermostatClient
    assert created[0].profile == profile


@pytest.mark.parametrize("profile", [VAILLANT_PROFILE, MIGO_PROFILE])
async def test_gateway_reachability_falls_back_to_homesdata(hass, profile):
    """Homesdata creates the entity and keeps it readable without homestatus."""

    cloud = Cloud()
    del cloud.gateway["reachable"]
    record = {"id": GATEWAY, "reachable": True}
    cloud.home["modules"] = [record, {"id": THERMOSTAT}]
    setup = await start(hass, cloud, profile)

    reachable = setup.get(f"{GATEWAY}_gateway_reachable")
    assert reachable.available and reachable.is_on is True

    record["reachable"] = False
    await setup.coordinator.async_refresh()
    assert reachable.available and reachable.is_on is False

    cloud.status_code = 429
    await setup.coordinator.async_refresh()
    assert reachable.available and reachable.is_on is False
    assert not setup.get(f"{GATEWAY}_water_pressure").available

    cloud.status_code = 200
    del record["reachable"]
    await setup.coordinator.async_refresh()
    assert reachable.available and reachable.is_on is None

    record["reachable"] = True
    await setup.coordinator.async_refresh()
    assert reachable.is_on is True
    await setup.close()


async def test_gateway_reachability_prefers_homestatus(hass):
    """Homesdata is only read when homestatus does not report the field."""

    cloud = Cloud()
    cloud.gateway["reachable"] = False
    cloud.home["modules"] = [{"id": GATEWAY, "reachable": True}]
    setup = await start(hass, cloud)

    assert setup.get(f"{GATEWAY}_gateway_reachable").is_on is False
    await setup.close()


@pytest.mark.parametrize(
    "modules",
    [
        None,
        5,
        ["invalid", {"reachable": True}],
        [{"id": GATEWAY}],
        [{"id": GATEWAY, "reachable": 1}],
        [{"id": THERMOSTAT, "reachable": True}],
        [{"id": GATEWAY, "reachable": True}, {"id": GATEWAY, "reachable": False}],
    ],
)
async def test_gateway_reachability_needs_a_valid_record(hass, modules):
    """A missing, invalid or conflicting record creates no gateway entity."""

    cloud = Cloud()
    del cloud.gateway["reachable"]
    cloud.home["modules"] = modules
    setup = await start(hass, cloud)

    assert f"{GATEWAY}_gateway_reachable" not in setup.ids()
    await setup.close()


@pytest.mark.parametrize("value", [0, 49.0, 67.25])
async def test_signal_strength_format(hass, value):
    """Report whole numbers as integers without rounding fractional samples."""
    cloud = Cloud()
    cloud.gateway["wifi_strength"] = cloud.thermostat["rf_strength"] = value
    setup = await start(hass, cloud)
    for key in (f"{GATEWAY}_wifi_strength", f"{THERMOSTAT}_rf_strength"):
        entity = setup.get(key)
        assert entity.native_value == value
        assert type(entity.native_value) is (int if float(value).is_integer() else float)
        assert entity.native_unit_of_measurement is None
    await setup.close()


@pytest.mark.parametrize("value", ["high", "full", "future_state"])
async def test_battery_state_preserves_raw_value(hass, value):
    """Translate only the display label, leaving automation states intact."""
    cloud = Cloud()
    cloud.thermostat["battery_state"] = value
    setup = await start(hass, cloud)
    entity = setup.get(f"{THERMOSTAT}_battery_state")
    assert entity.translation_key == "battery_state"
    assert entity.native_value == value
    await setup.close()
