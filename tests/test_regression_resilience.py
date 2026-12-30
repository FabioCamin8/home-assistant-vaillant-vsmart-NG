"""Regression tests for API and measurement failure handling."""
import traceback
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from homeassistant.components.climate.const import (
    PRESET_AWAY,
    PRESET_NONE,
    HVACMode,
)
from homeassistant.exceptions import HomeAssistantError
import pytest
from vaillant_netatmo_api_ng import (
    ApiException,
    MeasurementType,
    NonOkResponseException,
    RequestClientException,
    RequestUnauthorizedException,
    ThermostatClient,
)

from custom_components.vaillant_vsmart_ng.climate import VaillantClimate
from custom_components.vaillant_vsmart_ng.command_errors import describe_error
from custom_components.vaillant_vsmart_ng.const import DOMAIN
from custom_components.vaillant_vsmart_ng.entity import (
    VaillantCoordinator,
    VaillantDeviceEntity,
    VaillantModuleEntity,
    VaillantProgramEntity,
    VaillantMeasurementEntity,
)
from custom_components.vaillant_vsmart_ng.number import VaillantDeviceNumber
from custom_components.vaillant_vsmart_ng.sensor import (
    VaillantDurationSensor,
    VaillantEnergySensor,
)
from custom_components.vaillant_vsmart_ng.switch import (
    VaillantHwbSwitch,
    VaillantScheduleSwitch,
)
from custom_components.vaillant_vsmart_ng.water_heater import (
    SUPPORTED_WATER_HEATER_MODES,
    VaillantWaterHeater,
)

from .conftest import CONFIG_ENTRY_ID
from .test_home_targeting import TWO_HOMES, coordinator_for


def api_error(message):
    """Build an API exception with the constructor required by the client library."""
    return ApiException(message, None, None)


async def test_measurement_api_error_does_not_abort_coordinator_refresh(hass):
    """A failure for one measurement type must not discard the other data."""
    module = SimpleNamespace(id="module", therm_program_list=[])
    device = SimpleNamespace(id="device", modules=[module])
    client = MagicMock()
    client.async_get_homes_data = AsyncMock(return_value=[])
    client.async_get_thermostats_data = AsyncMock(return_value=[device])
    failed_type = MeasurementType.SUM_ENERGY_GAS_HEATING

    async def get_measure(device_id, module_id, measurement_type, scale, date_begin):
        if measurement_type == failed_type:
            raise api_error("measurement endpoint unavailable")
        return [SimpleNamespace(value=[12])]

    client.async_get_measure = AsyncMock(side_effect=get_measure)
    data = await VaillantCoordinator(hass, client)._update_method()

    assert data.devices == {"device": device}
    assert data.measurements[("device", "module", failed_type)] == []
    assert data.measurements[("device", "module", MeasurementType.SUM_ENERGY_GAS_WATER)]


@pytest.mark.parametrize(
    ("sensor_class", "measurement_type", "measurements"),
    [
        (VaillantEnergySensor, MeasurementType.SUM_ENERGY_GAS_HEATING, {}),
        (VaillantEnergySensor, MeasurementType.SUM_ENERGY_GAS_HEATING,
         {("device", "module", MeasurementType.SUM_ENERGY_GAS_HEATING): []}),
        (VaillantDurationSensor, MeasurementType.SUM_BOILER_ON, {}),
        (VaillantDurationSensor, MeasurementType.SUM_BOILER_ON,
         {("device", "module", MeasurementType.SUM_BOILER_ON): []}),
    ],
)
def test_measurement_sensor_returns_none_for_missing_or_empty_data(
    sensor_class, measurement_type, measurements
):
    """Missing and empty measurement lists must produce an unavailable value."""
    coordinator = MagicMock()
    coordinator.data = SimpleNamespace(
        client=MagicMock(),
        devices={"device": SimpleNamespace(id="device")},
        modules={"module": SimpleNamespace(id="module")},
        measurements=measurements,
    )
    sensor = sensor_class(coordinator, "device", "module", measurement_type)
    assert sensor.native_value is None


async def test_hot_water_boost_api_error_is_reported_and_not_refreshed():
    """A failed boost command must raise a HA error without refreshing."""
    client = MagicMock()
    client.async_set_state_for_module = AsyncMock(
        side_effect=api_error("command failed")
    )
    coordinator = MagicMock()
    coordinator.data = SimpleNamespace(
        client=client,
        homes={"home": SimpleNamespace(
            id="home", rooms=[SimpleNamespace(id="room", module_ids=["module"])]
        )},
        devices={"device": SimpleNamespace(
            id="device", modules=[SimpleNamespace(id="module")]
        )},
    )
    coordinator.async_request_refresh = AsyncMock()
    switch = VaillantHwbSwitch(coordinator, "device")

    with pytest.raises(HomeAssistantError, match="Unable to enable hot water boost"):
        await switch.async_turn_on()
    coordinator.async_request_refresh.assert_not_awaited()


async def test_schedule_switch_cannot_be_turned_off():
    """Schedules are changed by selecting another schedule, not switched off."""
    switch = VaillantScheduleSwitch(MagicMock(), "device", "module", "program")
    with pytest.raises(HomeAssistantError, match="cannot be switched off"):
        await switch.async_turn_off()


@pytest.mark.parametrize(
    "entity_class",
    [
        VaillantDeviceEntity,
        VaillantModuleEntity,
        VaillantProgramEntity,
        VaillantMeasurementEntity,
    ],
)
@pytest.mark.parametrize(
    ("firmware", "expected"),
    [(123, "123"), ("12.34", "12.34"), (None, None)],
)
async def test_device_info_firmware_version_is_string_or_none(
    hass, device_registry, entity_class, firmware, expected
):
    """Home Assistant device registry requires sw_version to be str or None."""
    device = SimpleNamespace(
        id="device", station_name="Boiler", type="NAPlug", firmware=firmware
    )
    module = SimpleNamespace(
        id="module", module_name="Thermostat", firmware=firmware
    )
    coordinator = MagicMock()
    coordinator.data = SimpleNamespace(
        devices={"device": device},
        modules={"module": module},
        programs={"program": SimpleNamespace(id="program")},
    )
    coordinator.config_entry = SimpleNamespace(entry_id=CONFIG_ENTRY_ID)

    if entity_class is VaillantDeviceEntity:
        entity = entity_class(coordinator, "device")
        expected_identifiers = {(DOMAIN, "device")}
    elif entity_class is VaillantModuleEntity:
        entity = entity_class(coordinator, "device", "module")
        expected_identifiers = {(DOMAIN, "module")}
    elif entity_class is VaillantProgramEntity:
        entity = entity_class(coordinator, "device", "module", "program")
        expected_identifiers = {(DOMAIN, "module")}
    else:
        entity = entity_class(
            coordinator, "device", "module", MeasurementType.SUM_BOILER_ON
        )
        expected_identifiers = {(DOMAIN, "module")}

    entity.hass = hass
    info = entity.device_info
    assert info["sw_version"] == expected
    assert info["sw_version"] is None or isinstance(info["sw_version"], str)
    assert info["identifiers"] == expected_identifiers
    assert entity.unique_id == ("device" if entity_class is VaillantDeviceEntity else
                                "module" if entity_class is VaillantModuleEntity else
                                "program" if entity_class is VaillantProgramEntity else
                                f"module_{MeasurementType.SUM_BOILER_ON}")


# The commands that send one request and then refresh: entity, call and error message.
CLIMATE = (VaillantClimate, "device", "thermostat")
SCHEDULE = (VaillantScheduleSwitch, "device", "thermostat", "program")
BOOST = (VaillantHwbSwitch, "device")
COMMANDS = {
    "climate-heat": (
        CLIMATE, "async_set_hvac_mode", (HVACMode.HEAT,), "Unable to set HVAC mode"),
    "climate-auto": (
        CLIMATE, "async_set_hvac_mode", (HVACMode.AUTO,), "Unable to set HVAC mode"),
    "climate-away": (
        CLIMATE, "async_set_preset_mode", (PRESET_AWAY,), "Unable to set HVAC preset"),
    "climate-no-preset": (
        CLIMATE, "async_set_preset_mode", (PRESET_NONE,), "Unable to set HVAC preset"),
    "climate-temperature": (
        CLIMATE, "async_set_temperature", {"temperature": 20.5},
        "Unable to set target temperature"),
    "schedule": (SCHEDULE, "async_turn_on", (), "Unable to activate schedule"),
    "boost-on": (BOOST, "async_turn_on", (), "Unable to enable hot water boost"),
    "boost-off": (BOOST, "async_turn_off", (), "Unable to disable hot water boost"),
    "setpoint-duration": (
        (VaillantDeviceNumber, "device"), "async_set_native_value", (90,),
        "Unable to update default setpoint duration"),
    "water-temperature": (
        (VaillantWaterHeater, "device"), "async_set_temperature", {"temperature": 50},
        "Unable to set water temperature"),
    **{
        f"water-heater-{mode}": (
            (VaillantWaterHeater, "device"), "async_set_operation_mode", (mode,),
            "Unable to set water heater operation mode")
        for mode in SUPPORTED_WATER_HEATER_MODES
    },
}
PRIVATE = "private-value"
every_command = pytest.mark.parametrize("command", COMMANDS)


def http_error(exception_class, status):
    """Build an exception whose request and response both hold a private value."""
    url = "https://example.invalid"
    request = SimpleNamespace(method="POST", url=url, content=PRIVATE.encode())
    response = SimpleNamespace(
        status_code=status, url=url, content=PRIVATE.encode(), elapsed=0
    )
    return exception_class("failed", request, response)


def prepare(command, **cloud):
    """Return the coordinator, the simulated cloud and the call, using the real client."""
    (entity_class, *ids), method, arguments, _ = COMMANDS[command]
    coordinator = coordinator_for(TWO_HOMES)
    coordinator.data.modules["thermostat"].measured = SimpleNamespace(temperature=19)
    client = object.__new__(ThermostatClient)
    client._post = client._old_post = AsyncMock(**cloud)
    coordinator.data.client = client
    call = getattr(entity_class(coordinator, *ids), method)
    if isinstance(arguments, dict):
        return coordinator, client._post, lambda: call(**arguments)
    return coordinator, client._post, lambda: call(*arguments)


@every_command
async def test_accepted_command_is_sent_once_and_refreshed(command):
    """The baseline for the rejected commands below."""
    coordinator, cloud, call = prepare(command, return_value={"status": "ok"})

    await call()

    cloud.assert_awaited_once()
    coordinator.async_request_refresh.assert_awaited_once_with()


@every_command
@pytest.mark.parametrize(
    ("cloud", "reason"),
    [
        ({"return_value": {"status": "error", "body": {"errors": [PRIVATE]}}},
         "NonOkResponseException"),
        ({"side_effect": http_error(RequestClientException, 400)},
         "RequestClientException, HTTP 400"),
    ],
    ids=["application-error", "http-400"],
)
async def test_rejected_command_reports_its_own_error(command, cloud, reason, caplog):
    """Raise the operation's error after one request, without refresh or raw response."""
    coordinator, cloud, call = prepare(command, **cloud)
    message = COMMANDS[command][-1]

    with pytest.raises(HomeAssistantError) as error:
        await call()

    assert str(error.value) == message
    cloud.assert_awaited_once()
    coordinator.async_request_refresh.assert_not_awaited()
    assert f"{message}: {reason}" in caplog.messages
    # Older Home Assistant versions log the traceback of a failed service call.
    shown = "".join(traceback.format_exception(error.value)) + caplog.text
    assert PRIVATE not in shown


@every_command
async def test_unauthorized_command_is_still_raised_unchanged(command):
    """Only the refresh turns this exception into a new login."""
    unauthorized = http_error(RequestUnauthorizedException, 401)
    coordinator, cloud, call = prepare(command, side_effect=unauthorized)

    with pytest.raises(RequestUnauthorizedException) as error:
        await call()

    assert error.value is unauthorized
    cloud.assert_awaited_once()
    coordinator.async_request_refresh.assert_not_awaited()


def test_error_description_has_no_request_or_response():
    """Name the exception type and the HTTP status only."""
    rejected = NonOkResponseException("failed", data=PRIVATE, body=PRIVATE)
    assert describe_error(rejected) == "NonOkResponseException"
    assert describe_error(api_error(PRIVATE)) == "ApiException"
    failed = http_error(RequestClientException, 404)
    assert describe_error(failed) == "RequestClientException, HTTP 404"
