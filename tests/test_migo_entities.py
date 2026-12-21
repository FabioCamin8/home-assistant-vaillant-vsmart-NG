"""Entity-level tests for the MiGo settings additions."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from vaillant_netatmo_api_ng import Device, Home

from custom_components.vaillant_vsmart_ng import button, number, select, sensor, switch
from custom_components.vaillant_vsmart_ng.const import DOMAIN
from custom_components.vaillant_vsmart_ng.entity import (
    _async_load_migo_settings,
    VaillantCoordinator,
    VaillantData,
)
from custom_components.vaillant_vsmart_ng.migo_client import MigoThermostatClient
from custom_components.vaillant_vsmart_ng.number import (
    VaillantDhwSetpointNumber,
    VaillantHeatingCurveNumber,
    VaillantHysteresisNumber,
    VaillantPidPeriodNumber,
    VaillantRoomTemperatureOffsetNumber,
)
from custom_components.vaillant_vsmart_ng.select import (
    VaillantDhwControlSelect,
    VaillantHeatingAlgorithmSelect,
    VaillantHeatingTypeSelect,
)
from custom_components.vaillant_vsmart_ng.sensor import (
    VaillantHeatingPowerRequestSensor,
)
from custom_components.vaillant_vsmart_ng.switch import (
    VaillantAnticipationSwitch,
    VaillantDhwAlwaysOnSwitch,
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


async def test_heating_curve_and_hysteresis_values(hass):
    """Read the app's stored heating curve and hysteresis."""

    coordinator = make_coordinator(hass, MagicMock())
    curve = VaillantHeatingCurveNumber(coordinator, "gateway")
    hysteresis = VaillantHysteresisNumber(coordinator, "gateway")

    assert curve.native_value == 2.6
    assert hysteresis.native_value == 0.4
    assert curve.unique_id == "gateway_heating_curve"
    assert curve.extra_state_attributes == {"reported_by_api": True}


async def test_heating_curve_write_uses_api_units(hass):
    """The number entity forwards the UI value; the client converts it."""

    client = MagicMock()
    client.async_set_heating_curve = AsyncMock()
    coordinator = make_coordinator(hass, client)
    entity = VaillantHeatingCurveNumber(coordinator, "gateway")

    await entity.async_set_native_value(3.2)

    client.async_set_heating_curve.assert_awaited_once_with("gateway", 3.2)
    coordinator.async_request_refresh.assert_awaited_once()


async def test_heating_type_algorithm_and_dhw_selects(hass):
    """Home and module option entities expose the captured values."""

    coordinator = make_coordinator(hass, MagicMock())

    heating_type = VaillantHeatingTypeSelect(coordinator, "gateway")
    algorithm = VaillantHeatingAlgorithmSelect(coordinator, "gateway")
    dhw_control = VaillantDhwControlSelect(coordinator, "gateway")

    assert heating_type.current_option == "radiator"
    assert algorithm.current_option == "pid_algo"
    assert dhw_control.current_option == "water_tank"
    assert heating_type.options == ["radiator", "subfloor", "unknown"]


async def test_anticipation_and_dhw_always_on_switches(hass):
    """Home-level and module-level switches read their API fields."""

    coordinator = make_coordinator(hass, MagicMock())

    assert VaillantAnticipationSwitch(coordinator, "gateway").is_on is True
    assert VaillantDhwAlwaysOnSwitch(coordinator, "gateway").is_on is True


async def test_remaining_settings_values(hass):
    """PID period, DHW setpoint and the per-room offset are readable."""

    coordinator = make_coordinator(hass, MagicMock())

    assert VaillantPidPeriodNumber(coordinator, "gateway").native_value == 7.0
    assert VaillantDhwSetpointNumber(coordinator, "gateway").native_value == 55.0

    offset = VaillantRoomTemperatureOffsetNumber(
        coordinator, "gateway", "home", "room", "Living"
    )
    assert offset.native_value == -0.5
    assert offset.name == "Living temperature offset"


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


async def test_platforms_create_migo_entities(hass):
    """Every added platform registers its entities from coordinator data."""

    coordinator = make_coordinator(hass, MagicMock())
    hass.data.setdefault(DOMAIN, {})["entry"] = coordinator
    entry = SimpleNamespace(entry_id="entry")

    created = {}
    for platform in (number, select, switch, sensor, button):
        entities = []

        def collect(new_entities, bucket=entities):
            bucket.extend(list(new_entities))

        await platform.async_setup_entry(hass, entry, collect)
        created[platform.__name__.rsplit(".", 1)[-1]] = entities

    curve = [
        entity
        for entity in created["number"]
        if isinstance(entity, VaillantHeatingCurveNumber)
    ]
    assert len(curve) == 1
    assert any(
        isinstance(entity, VaillantHeatingTypeSelect)
        for entity in created["select"]
    )
    assert any(
        isinstance(entity, VaillantAnticipationSwitch)
        for entity in created["switch"]
    )
    assert any(
        isinstance(entity, VaillantHeatingPowerRequestSensor)
        for entity in created["sensor"]
    )
    assert any(
        entity.translation_key == "reset_heating_curve"
        for entity in created["button"]
    )
