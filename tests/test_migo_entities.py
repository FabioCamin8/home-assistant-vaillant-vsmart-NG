"""Entity-level tests for the MiGo read-only additions."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from homeassistant.components.climate.const import HVACMode
import pytest
from vaillant_netatmo_api_ng import (
    Device,
    Home,
    NonOkResponseException,
    RequestUnauthorizedException,
)

from custom_components.vaillant_vsmart_ng import (
    binary_sensor,
    number,
    select,
    sensor,
    switch,
)
from custom_components.vaillant_vsmart_ng.climate import VaillantClimate
from custom_components.vaillant_vsmart_ng.const import DOMAIN
from custom_components.vaillant_vsmart_ng.entity import (
    _async_load_migo_settings,
    VaillantCoordinator,
    VaillantData,
)
from custom_components.vaillant_vsmart_ng.migo_client import MigoThermostatClient
from custom_components.vaillant_vsmart_ng.room_setpoint import RoomSetpoint
from custom_components.vaillant_vsmart_ng.sensor import (
    VaillantHeatingPowerRequestSensor,
)


def make_coordinator(hass, client):
    """Build a coordinator with one gateway, thermostat and room."""

    coordinator = VaillantCoordinator(hass, client)
    home = Home(
        id="home",
        name="Home",
        rooms=[{"id": "room", "module_ids": ["thermostat"]}],
    )
    device = Device(
        _id="gateway",
        type="NAVaillant",
        station_name="Boiler",
        system_mode="winter",
        modules=[{"_id": "thermostat", "type": "NAThermVaillant"}],
    )
    data = VaillantData(
        client,
        [home],
        [device],
        {},
        heating_power_requests={"thermostat": 42.0},
        module_configs={
            "gateway": {
                "heating_curve_slope": 26,
                "therm_heating_algorithm": "pid_algo",
                "simple_heating_algo_deadband": 3,
                "pid_algo_period": 50,
                "dhw_setpoint_temperature": 55,
                "dhw_temperature_min": 45,
                "dhw_temperature_max": 60,
                "dhw_always_on": True,
                "dhw_control": "water_tank",
            }
        },
        home_configs={"home": {"id": "home"}},
        home_settings={
            "home": {
                "therm_heating_type": "radiator",
                "anticipation": True,
                "therm_setpoint_default_duration": 180,
            }
        },
        room_settings={
            "room": {
                "name": "Living",
                "measure_offset_NAVaillant_temperature": -0.5,
            }
        },
    )
    coordinator.data = data
    coordinator.last_update_success = True
    coordinator.async_request_refresh = AsyncMock()
    return coordinator


async def test_unique_ids_do_not_collide_across_platforms(hass):
    """Every entity of a platform domain has its own unique_id."""

    from importlib import import_module

    from custom_components.vaillant_vsmart_ng.const import PLATFORMS

    coordinator = make_coordinator(hass, MagicMock())
    coordinator.data.module_configs["thermostat"] = {"battery_state": "full"}
    coordinator.data.room_humidities["thermostat"] = 50.0
    hass.data.setdefault(DOMAIN, {})["unique"] = coordinator
    entry = SimpleNamespace(entry_id="unique")

    for name in PLATFORMS:
        platform = import_module(f"custom_components.vaillant_vsmart_ng.{name}")
        created = []
        await platform.async_setup_entry(hass, entry, created.extend)
        unique_ids = [entity.unique_id for entity in created]
        assert len(unique_ids) == len(set(unique_ids)), name


class RecordingMigoClient(MigoThermostatClient):
    """MiGo client that records quick-action writes."""

    def __init__(self):
        """Do not construct an HTTP transport."""

        self.calls = []

def make_migo_coordinator(
    hass,
    *,
    therm_mode="schedule",
    room_mode="home",
    target=21.0,
    away_endtime=None,
    schedules=None,
):
    """Build a coordinator with MiGo quick-action data."""

    client = RecordingMigoClient()
    coordinator = VaillantCoordinator(hass, client)
    home = Home(
        id="home",
        name="Home",
        rooms=[{"id": "room", "module_ids": ["thermostat"]}],
    )
    device = Device(
        _id="gateway",
        type="NAVaillant",
        station_name="Boiler",
        system_mode="winter",
        modules=[{"_id": "thermostat", "type": "NAThermVaillant"}],
    )
    coordinator.data = VaillantData(
        client,
        [home],
        [device],
        {},
        room_temperatures={"thermostat": 20.0},
        boiler_statuses={"thermostat": True},
        room_setpoints={
            "thermostat": RoomSetpoint(room_mode, target)
        },
        module_configs={"gateway": {}, "thermostat": {}},
        home_configs={"home": {"id": "home"}},
        home_settings={
            "home": {
                "therm_mode": therm_mode,
                "therm_mode_endtime": away_endtime,
                "therm_setpoint_default_duration": 180,
                "schedules": schedules or [],
            }
        },
        room_settings={"room": {"name": "Living"}},
        room_modes={"thermostat": room_mode},
        boiler_modes={"home": "normal"},
    )
    coordinator.last_update_success = True
    coordinator.async_request_refresh = AsyncMock()
    return coordinator


async def test_heating_power_request_sensor(hass):
    """The live power request is mapped to its thermostat module."""

    coordinator = make_coordinator(hass, MagicMock())
    sensor = VaillantHeatingPowerRequestSensor(
        coordinator, "gateway", "thermostat"
    )

    assert sensor.native_value == 42.0
    assert sensor.native_unit_of_measurement == "%"


class SettingsClient(MigoThermostatClient):
    """Minimal MiGo client that only serves settings responses."""

    def __init__(self):
        """Do not construct an HTTP transport."""

    async def async_get_home_config(self, home_id):
        """Return a module with a heating curve and a room offset."""

        return {
            "home": {
                "id": home_id,
                "modules": [{"id": "gateway", "heating_curve_slope": 20}],
                "rooms": [
                    {
                        "id": "room",
                        "measure_offset_NAVaillant_temperature": -0.5,
                    }
                ],
            }
        }

    async def async_get_readonly_device_states(self):
        """Return a module with the hysteresis value."""

        return [{"id": "gateway", "simple_heating_algo_deadband": 5}]


async def test_settings_merge_configs_and_readonly_state(hass):
    """Both settings sources are merged, readonly state overriding."""

    home = Home(
        id="home",
        name="Home",
        rooms=[{"id": "room", "name": "Living", "module_ids": ["thermostat"]}],
    )
    room_settings = {"room": {"name": "Living"}}
    module_configs, home_configs = await _async_load_migo_settings(
        SettingsClient(), [home], room_settings
    )

    assert module_configs["gateway"]["heating_curve_slope"] == 20
    assert module_configs["gateway"]["simple_heating_algo_deadband"] == 5
    assert home_configs["home"]["id"] == "home"
    assert room_settings["room"]["measure_offset_NAVaillant_temperature"] == -0.5


class FailingSettingsClient(SettingsClient):
    """Client whose getconfigs response is an application-level error."""

    async def async_get_home_config(self, home_id):
        """Fail the way the client does for an invalid getconfigs response."""

        raise NonOkResponseException("Invalid MiGo getconfigs response")


async def test_settings_failure_keeps_refresh_going(hass):
    """An invalid getconfigs response skips only that source."""

    home = Home(id="home", name="Home", rooms=[])
    module_configs, home_configs = await _async_load_migo_settings(
        FailingSettingsClient(), [home], {}
    )

    assert home_configs == {}
    assert module_configs["gateway"]["simple_heating_algo_deadband"] == 5


def _unauthorized():
    from datetime import timedelta

    from httpx import Request, Response

    request = Request("POST", "https://app.netatmo.net/")
    response = Response(401, request=request)
    response.elapsed = timedelta(0)
    return RequestUnauthorizedException("unauthorized", request, response)


class UnauthorizedConfigsClient(SettingsClient):
    """Client whose getconfigs read fails authentication."""

    async def async_get_home_config(self, home_id):
        """Fail with HTTP 401."""

        raise _unauthorized()


class UnauthorizedReadonlyClient(SettingsClient):
    """Client whose getreadonlydevicestate read fails authentication."""

    async def async_get_readonly_device_states(self):
        """Fail with HTTP 401."""

        raise _unauthorized()


@pytest.mark.parametrize(
    "client_cls", [UnauthorizedConfigsClient, UnauthorizedReadonlyClient]
)
async def test_settings_authentication_error_is_raised(hass, client_cls):
    """HTTP 401 on an optional read reaches the coordinator's reauth handling."""

    home = Home(id="home", name="Home", rooms=[])
    with pytest.raises(RequestUnauthorizedException):
        await _async_load_migo_settings(client_cls(), [home], {})


class UnauthorizedRefreshClient(UnauthorizedConfigsClient):
    """Client for a full refresh whose getconfigs read fails authentication."""

    async def async_get_homes_data_with_raw(self):
        """Return one home without thermostats."""

        return [Home(id="home", name="Home", rooms=[])], [{"id": "home"}]

    async def async_get_thermostats_data(self):
        """Return no devices."""

        return []


async def test_refresh_turns_settings_401_into_reauth(hass):
    """The coordinator converts a 401 from getconfigs into ConfigEntryAuthFailed."""

    from homeassistant.exceptions import ConfigEntryAuthFailed

    coordinator = VaillantCoordinator(hass, UnauthorizedRefreshClient())
    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator._update_method()


class DhwSettingsClient(SettingsClient):
    """Client whose getconfigs response only contains DHW fields."""

    async def async_get_home_config(self, home_id):
        """Return a sparse getconfigs response without module settings."""

        return {
            "home": {
                "id": home_id,
                "modules": [{"id": "gateway", "dhw_always_on": False}],
                "rooms": [],
            }
        }

    async def async_get_readonly_device_states(self):
        """Return no read-only module state."""

        return []


async def test_settings_merge_preserves_detailed_static_fields(hass):
    """A sparse getconfigs response must not drop detailed homesdata fields."""

    home = Home(id="home", name="Home", rooms=[])
    static_configs = {
        "gateway": {
            "id": "gateway",
            "heating_curve_slope": 5,
            "therm_heating_algorithm": "pid_algo",
            "pid_algo_period": 32,
        }
    }
    module_configs, _ = await _async_load_migo_settings(
        DhwSettingsClient(), [home], {}, static_configs
    )

    assert module_configs["gateway"]["dhw_always_on"] is False
    assert module_configs["gateway"]["heating_curve_slope"] == 5
    assert module_configs["gateway"]["therm_heating_algorithm"] == "pid_algo"
    assert module_configs["gateway"]["pid_algo_period"] == 32


async def test_boiler_mode_and_diagnostic_entities(hass):
    """Derived boiler mode and raw error/diagnostic fields are exposed."""

    coordinator = make_migo_coordinator(hass)
    coordinator.data.module_configs["gateway"] = {
        "boiler_error": ["maintenance", "water_pressure"],
        "ebus_error": True,
        "water_pressure": 1.4,
        "wifi_strength": 80,
    }
    coordinator.data.module_configs["thermostat"] = {
        "reachable": False,
        "rf_strength": 70,
    }
    coordinator.data.room_humidities["thermostat"] = 55.0

    assert sensor.VaillantBoilerModeSensor(
        coordinator, "gateway"
    ).native_value == "normal"
    assert sensor.VaillantWaterPressureSensor(
        coordinator, "gateway"
    ).native_value == 1.4
    assert sensor.VaillantRoomHumiditySensor(
        coordinator, "gateway", "thermostat"
    ).native_value == 55.0

    assert binary_sensor.VaillantMaintenanceBinarySensor(
        coordinator, "gateway"
    ).is_on is True
    assert binary_sensor.VaillantWaterPressureLowBinarySensor(
        coordinator, "gateway"
    ).is_on is True
    assert binary_sensor.VaillantEbusErrorBinarySensor(
        coordinator, "gateway"
    ).is_on is True
    assert binary_sensor.VaillantReachableBinarySensor(
        coordinator, "gateway", "thermostat"
    ).is_on is False


async def test_vsmart_client_keeps_upstream_entities_and_presets(hass):
    """A plain vSMART client gets no MiGo entities, presets or HVAC modes."""

    from vaillant_netatmo_api_ng import ThermostatClient

    from custom_components.vaillant_vsmart_ng import climate as climate_platform

    client = MagicMock(spec=ThermostatClient)
    coordinator = VaillantCoordinator(hass, client)
    coordinator.data = VaillantData(
        client,
        [Home(id="home", name="Home", rooms=[{"id": "room", "module_ids": ["thermostat"]}])],
        [
            Device(
                _id="gateway",
                type="NAVaillant",
                station_name="Boiler",
                system_mode="winter",
                modules=[{"_id": "thermostat", "type": "NAThermVaillant"}],
            )
        ],
        {},
        room_setpoints={"thermostat": RoomSetpoint("hg", 7.0)},
        room_modes={"thermostat": "hg"},
    )
    coordinator.last_update_success = True
    hass.data.setdefault(DOMAIN, {})["vsmart"] = coordinator
    entry = SimpleNamespace(entry_id="vsmart")

    upstream_classes = {
        "VaillantDeviceNumber",
        "VaillantScheduleSelect",
        "VaillantScheduleSwitch",
        "VaillantHwbSwitch",
        "VaillantTemperatureSensor",
        "VaillantBatterySensor",
        "VaillantEnergySensor",
        "VaillantDurationSensor",
    }
    for platform in (number, select, switch, sensor, binary_sensor):
        created = []
        await platform.async_setup_entry(hass, entry, created.extend)
        assert {type(entity).__name__ for entity in created} <= upstream_classes

    climate = VaillantClimate(coordinator, "gateway", "thermostat")
    assert climate.preset_modes == climate_platform.SUPPORTED_PRESET_MODES
    assert climate.hvac_modes == climate_platform.SUPPORTED_HVAC_MODES
    assert climate.supported_features == climate_platform.SUPPORTED_FEATURES
    # homestatus room modes feed MiGo presets only; vSMART keeps its mapping.
    assert climate.hvac_mode == HVACMode.AUTO
    assert climate.preset_mode in climate_platform.SUPPORTED_PRESET_MODES


async def test_setup_entry_selects_client_by_account(hass, monkeypatch):
    """Entries keep ThermostatClient for vSMART and get the MiGo extension."""

    from vaillant_netatmo_api_ng import ThermostatClient

    import custom_components.vaillant_vsmart_ng as integration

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
        hass,
        "config_entries",
        SimpleNamespace(async_forward_entry_setups=AsyncMock()),
    )
    hass.data.setdefault(DOMAIN, {})

    for client_id in ("example_client_vaillant", "example_client_sdbg"):
        entry = SimpleNamespace(
            entry_id=client_id,
            data={"client_id": client_id, "client_secret": "x", "token": "{}"},
        )
        assert await integration.async_setup_entry(hass, entry)

    assert type(created[0]) is ThermostatClient
    assert isinstance(created[1], MigoThermostatClient)


async def test_platforms_create_migo_entities(hass):
    """MiGo data adds the read-only sensors and binary sensors."""

    coordinator = make_coordinator(hass, MagicMock())
    hass.data.setdefault(DOMAIN, {})["entry"] = coordinator
    entry = SimpleNamespace(entry_id="entry")

    sensors = []
    await sensor.async_setup_entry(hass, entry, sensors.extend)
    binary_sensors = []
    await binary_sensor.async_setup_entry(hass, entry, binary_sensors.extend)

    assert any(
        isinstance(entity, VaillantHeatingPowerRequestSensor) for entity in sensors
    )
    assert any(entity.translation_key == "boiler_mode" for entity in sensors)
    assert any(
        entity.translation_key == "boiler_error" for entity in binary_sensors
    )
