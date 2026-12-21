"""Entity-level tests for the MiGo settings additions."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from homeassistant.components.climate.const import (
    PRESET_AWAY,
    PRESET_BOOST,
    HVACMode,
)
from vaillant_netatmo_api_ng import Device, Home

from custom_components.vaillant_vsmart_ng import (
    binary_sensor,
    button,
    const,
    number,
    select,
    sensor,
    switch,
)
try:
    from custom_components.vaillant_vsmart_ng import datetime as datetime_platform
except ImportError:
    datetime_platform = None
from custom_components.vaillant_vsmart_ng.climate import (
    PRESET_DHW_ONLY,
    PRESET_FROST_GUARD,
    PRESET_NORMAL,
    VaillantClimate,
)
from custom_components.vaillant_vsmart_ng.const import DOMAIN
from custom_components.vaillant_vsmart_ng.entity import (
    _async_load_migo_settings,
    VaillantCoordinator,
    VaillantData,
)
from custom_components.vaillant_vsmart_ng.migo_client import MigoThermostatClient
from custom_components.vaillant_vsmart_ng.room_setpoint import RoomSetpoint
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
    VaillantRelayPolaritySelect,
)
from custom_components.vaillant_vsmart_ng.sensor import (
    VaillantHeatingPowerRequestSensor,
)
from custom_components.vaillant_vsmart_ng.switch import (
    VaillantAnticipationSwitch,
    VaillantDhwAlwaysOnSwitch,
)
from custom_components.vaillant_vsmart_ng.water_heater import (
    OPERATION_HEATING,
    OPERATION_HOT_WATER_ONLY,
    VaillantWaterHeater,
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


class RecordingMigoClient(MigoThermostatClient):
    """MiGo client that records quick-action writes."""

    def __init__(self):
        """Do not construct an HTTP transport."""

        self.calls = []

    async def async_set_home_therm_mode(self, home_id, mode, endtime=None):
        """Record a home mode write."""

        self.calls.append(("home_therm_mode", home_id, mode, endtime))

    async def async_set_temperature_control_mode(self, home_id, mode):
        """Record a temperature_control_mode write."""

        self.calls.append(("temperature_control_mode", home_id, mode))

    async def async_set_room_state(
        self, home_id, room_id, mode, temperature=None, end_time=None
    ):
        """Record a room state write."""

        self.calls.append(
            ("room_state", home_id, room_id, mode, temperature, end_time)
        )

    async def async_switch_home_schedule(self, home_id, schedule_id):
        """Record a schedule switch."""

        self.calls.append(("schedule", home_id, schedule_id))

    async def async_set_relay_polarity(self, device_id, inverted):
        """Record a polarity write."""

        self.calls.append(("relay_polarity", device_id, inverted))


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


async def test_hysteresis_and_pid_availability_follow_algorithm(hass):
    """Only the field used by the selected algorithm is available."""

    coordinator = make_coordinator(hass, MagicMock())
    hysteresis = VaillantHysteresisNumber(coordinator, "gateway")
    pid_period = VaillantPidPeriodNumber(coordinator, "gateway")

    assert hysteresis.available is False
    assert pid_period.available is True

    coordinator.data.module_configs["gateway"]["therm_heating_algorithm"] = (
        "simple_algo"
    )
    assert hysteresis.available is True
    assert pid_period.available is False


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


class DhwSettingsClient(SettingsClient):
    """Client whose getconfigs response only contains DHW fields."""

    async def async_get_home_config(self, home_id):
        """Return the sparse getconfigs shape seen on a real account."""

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


async def test_migo_climate_preset_derivation(hass):
    """Climate exposes the same quick-action state as the MiGo app."""

    normal = VaillantClimate(
        make_migo_coordinator(hass, room_mode="home"), "gateway", "thermostat"
    )
    assert normal.hvac_mode == HVACMode.AUTO
    assert normal.preset_mode == PRESET_NORMAL

    boost = VaillantClimate(
        make_migo_coordinator(
            hass, room_mode="manual", target=30.0
        ),
        "gateway",
        "thermostat",
    )
    assert boost.hvac_mode == HVACMode.HEAT
    assert boost.preset_mode == PRESET_BOOST

    dhw_only = VaillantClimate(
        make_migo_coordinator(hass, room_mode="hg"), "gateway", "thermostat"
    )
    assert dhw_only.hvac_mode == HVACMode.OFF
    assert dhw_only.preset_mode == PRESET_DHW_ONLY

    frost_guard = VaillantClimate(
        make_migo_coordinator(
            hass, therm_mode="hg", room_mode="home"
        ),
        "gateway",
        "thermostat",
    )
    assert frost_guard.hvac_mode == HVACMode.OFF
    assert frost_guard.preset_mode == PRESET_FROST_GUARD

    away = VaillantClimate(
        make_migo_coordinator(
            hass, therm_mode="away", room_mode="home"
        ),
        "gateway",
        "thermostat",
    )
    assert away.hvac_mode == HVACMode.AUTO
    assert away.preset_mode == PRESET_AWAY


async def test_migo_climate_writes_quick_actions(hass):
    """Preset writes use sethomedata and setstate in the app's order."""

    coordinator = make_migo_coordinator(hass, room_mode="home")
    climate = VaillantClimate(coordinator, "gateway", "thermostat")
    client = coordinator.data.client

    await climate.async_set_preset_mode(PRESET_DHW_ONLY)
    assert client.calls == [
        ("home_therm_mode", "home", "schedule", None),
        ("temperature_control_mode", "home", "cooling"),
        ("room_state", "home", "room", "hg", None, None),
    ]

    client.calls.clear()
    await climate.async_set_preset_mode(PRESET_AWAY)
    assert client.calls == [
        ("home_therm_mode", "home", "away", None)
    ]

    client.calls.clear()
    await climate.async_set_hvac_mode(HVACMode.HEAT)
    assert client.calls[0] == ("temperature_control_mode", "home", "heating")
    assert client.calls[1][0:4] == (
        "room_state",
        "home",
        "room",
        "manual",
    )


async def test_migo_climate_temperature_write_resets_dhw_only_first(hass):
    """A manual setpoint clears a leftover DHW-only home flag."""

    coordinator = make_migo_coordinator(hass, room_mode="home")
    climate = VaillantClimate(coordinator, "gateway", "thermostat")
    client = coordinator.data.client

    await climate.async_set_temperature(temperature=22.5)

    assert client.calls[0] == ("temperature_control_mode", "home", "heating")
    assert client.calls[1][0:5] == (
        "room_state",
        "home",
        "room",
        "manual",
        22.5,
    )


async def test_migo_water_heater_quick_action_modes(hass):
    """The water heater operation modes follow the app's quick actions."""

    coordinator = make_migo_coordinator(hass, room_mode="hg")
    coordinator.data.boiler_modes["home"] = "dhw_only"
    water_heater = VaillantWaterHeater(coordinator, "gateway")

    assert water_heater.current_operation == OPERATION_HOT_WATER_ONLY

    await water_heater.async_set_operation_mode(OPERATION_HEATING)
    assert coordinator.data.client.calls == [
        ("home_therm_mode", "home", "schedule", None),
        ("room_state", "home", "room", "home", None, None),
    ]


async def test_relay_polarity_select(hass):
    """The relay polarity setting reads and writes the behavior bit."""

    coordinator = make_migo_coordinator(hass)
    coordinator.data.module_configs["thermostat"] = {"behavior": 64}
    entity = VaillantRelayPolaritySelect(
        coordinator, "gateway", "thermostat"
    )

    assert entity.current_option == "inverted"
    await entity.async_select_option("normal")
    assert coordinator.data.client.calls == [
        ("relay_polarity", "thermostat", False)
    ]


async def test_away_switch_and_schedule_select(hass):
    """Away and active-schedule entities write the app's endpoints."""

    coordinator = make_migo_coordinator(
        hass,
        therm_mode="away",
        schedules=[
            {"id": "s1", "type": "therm", "name": "Comfort", "selected": True},
            {"id": "s2", "type": "therm", "name": "Eco"},
        ],
    )
    away = switch.VaillantAwayModeSwitch(coordinator, "gateway")
    schedule = select.VaillantActiveScheduleSelect(coordinator, "gateway")

    assert away.is_on is True
    assert schedule.options == ["Comfort", "Eco"]
    assert schedule.current_option == "Comfort"

    await away.async_turn_off()
    await schedule.async_select_option("Eco")

    assert coordinator.data.client.calls == [
        ("home_therm_mode", "home", "schedule", None),
        ("schedule", "home", "s2"),
    ]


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


async def test_away_until_datetime(hass):
    """Away-until reads homesdata and writes Away with an endtime."""

    if not (const.HAS_DATETIME and datetime_platform is not None):
        return

    from datetime import UTC, datetime, timedelta

    future = datetime.now(UTC) + timedelta(hours=2)
    endtime = int(future.timestamp())
    coordinator = make_migo_coordinator(
        hass, therm_mode="away", away_endtime=endtime
    )
    entity = datetime_platform.VaillantAwayUntilDateTime(
        coordinator, "gateway"
    )

    assert entity.native_value == datetime.fromtimestamp(endtime, tz=UTC)

    new_value = datetime.now(UTC) + timedelta(hours=3)
    await entity.async_set_value(new_value)
    assert coordinator.data.client.calls == [
        (
            "home_therm_mode",
            "home",
            "away",
            int(new_value.timestamp()),
        )
    ]


async def test_platforms_create_migo_entities(hass):
    """Every added platform registers its entities from coordinator data."""

    coordinator = make_coordinator(hass, MagicMock())
    hass.data.setdefault(DOMAIN, {})["entry"] = coordinator
    entry = SimpleNamespace(entry_id="entry")

    created = {}
    platforms = [number, select, switch, sensor, button, binary_sensor]
    if const.HAS_DATETIME and datetime_platform is not None:
        platforms.append(datetime_platform)
    for platform in platforms:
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
    assert any(
        entity.translation_key == "boiler_error"
        for entity in created["binary_sensor"]
    )
    if const.HAS_DATETIME and datetime_platform is not None:
        assert any(
            entity.translation_key == "away_until"
            for entity in created["datetime"]
        )
