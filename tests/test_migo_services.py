"""Tests for the MiGo schedule-sync service."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.vaillant_vsmart_ng.const import DOMAIN
from custom_components.vaillant_vsmart_ng.migo_client import MigoThermostatClient
from custom_components.vaillant_vsmart_ng.services import (
    SERVICE_SYNC_SCHEDULE,
    async_register_services,
    async_sync_schedule,
)


class FakeSyncClient(MigoThermostatClient):
    """Client that records a schedule write without a transport."""

    def __init__(self):
        """Do not construct an HTTP transport."""

        self._app_identifier = "app_thermostat_sdbg"
        self.payload = None

    async def async_sync_home_schedule(self, payload):
        """Record the submitted payload."""

        self.payload = payload


def make_schedule():
    """Return a schedule in the homesdata read shape."""

    return {
        "id": "schedule",
        "type": "therm",
        "name": "Winter",
        "selected": True,
        "default": False,
        "away_temp": 18,
        "hg_temp": 7,
        "zones": [
            {
                "id": "zone",
                "name": "Night",
                "type": 1,
                "rooms_temp": [
                    {"room_id": "room", "temp": 17}
                ],
                "modules": [],
            }
        ],
        "timetable": [{"zone_id": "zone", "m_offset": 0}],
    }


def make_hass():
    """Build the minimal Home Assistant object needed by the handler."""

    schedule = make_schedule()
    client = FakeSyncClient()
    coordinator = SimpleNamespace(
        last_update_success=True,
        data=SimpleNamespace(
            home_settings={
                "home": {
                    "id": "home",
                    "schedules": [schedule],
                    "therm_schedules": [schedule],
                }
            }
        ),
        client=client,
        async_request_refresh=AsyncMock(),
    )
    hass = SimpleNamespace(data={DOMAIN: {"entry": coordinator}})
    return hass, coordinator, client


async def test_sync_schedule_by_id_with_override():
    """The service finds the read schedule and sends the write shape."""

    hass, coordinator, client = make_hass()
    await async_sync_schedule(
        hass,
        {
            "schedule_id": "schedule",
            "schedule": {"name": "Renamed", "away_temp": 19},
        },
    )

    assert client.payload["schedule_id"] == "schedule"
    assert client.payload["schedule_type"] == "therm"
    assert client.payload["name"] == "Renamed"
    assert client.payload["away_temp"] == 19
    assert client.payload["hg_temp"] == 7
    assert client.payload["home_id"] == "home"
    assert client.payload["app_identifier"] == "app_thermostat_sdbg"
    assert client.payload["zones"][0]["rooms"] == [
        {
            "id": "room",
            "therm_setpoint_temperature": 17,
        }
    ]
    assert "rooms_temp" not in client.payload["zones"][0]
    coordinator.async_request_refresh.assert_awaited_once()


async def test_sync_schedule_by_name():
    """A current schedule name is enough to locate the target."""

    hass, _coordinator, client = make_hass()
    await async_sync_schedule(
        hass,
        {
            "schedule_name": "Winter",
            "schedule": {"name": "New name"},
        },
    )

    assert client.payload["schedule_id"] == "schedule"
    assert client.payload["name"] == "New name"


async def test_sync_schedule_missing_target():
    """The service reports a missing schedule instead of writing blindly."""

    hass, _coordinator, _client = make_hass()
    with pytest.raises(HomeAssistantError):
        await async_sync_schedule(hass, {"schedule_id": "missing"})


async def test_register_sync_schedule_service(hass):
    """The service is registered once with the integration domain."""

    await async_register_services(hass)
    assert hass.services.has_service(DOMAIN, SERVICE_SYNC_SCHEDULE)
