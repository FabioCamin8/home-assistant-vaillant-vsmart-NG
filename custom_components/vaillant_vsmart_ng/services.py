"""Services for saving existing MiGo heating schedules."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from vaillant_netatmo_api_ng import (
    ApiException,
    RequestUnauthorizedException,
)

from .const import DOMAIN
from .migo_client import MigoThermostatClient
from .migo_schedule import build_sync_schedule_payload

_LOGGER = logging.getLogger(__name__)

SERVICE_SYNC_SCHEDULE = "sync_schedule"

SYNC_SCHEDULE_SCHEMA = vol.Schema(
    {
        vol.Optional("schedule_id"): cv.string,
        vol.Optional("schedule_name"): cv.string,
        vol.Optional("home_id"): cv.string,
        vol.Optional("schedule"): dict,
    }
)


async def async_sync_schedule(
    hass: HomeAssistant, data: dict[str, Any]
) -> None:
    """Validate and apply a synchomeschedule service call."""

    schedule_override = data.get("schedule")
    if not isinstance(schedule_override, dict):
        schedule_override = {}
    target_id = (
        data.get("schedule_id")
        or schedule_override.get("schedule_id")
        or schedule_override.get("id")
    )
    target_name = data.get("schedule_name")
    home_filter = data.get("home_id")
    if target_id is None and target_name is None:
        raise HomeAssistantError(
            "Specify schedule_id, schedule_name, or a schedule with an id"
        )

    matches: list[tuple[Any, str, dict[str, Any]]] = []
    seen: set[tuple[int, str, str]] = set()
    for coordinator in hass.data.get(DOMAIN, {}).values():
        if not getattr(coordinator, "last_update_success", False):
            continue
        coordinator_data = getattr(coordinator, "data", None)
        home_settings = getattr(coordinator_data, "home_settings", {}) or {}
        for home_id, home in home_settings.items():
            if home_filter and home_id != home_filter:
                continue
            if not isinstance(home, dict):
                continue
            for key in ("schedules", "therm_schedules"):
                for candidate in home.get(key) or []:
                    if not isinstance(candidate, dict):
                        continue
                    candidate_id = candidate.get("id")
                    if candidate_id is None:
                        continue
                    if target_id is not None and str(candidate_id) != str(target_id):
                        continue
                    if (
                        target_name is not None
                        and str(candidate.get("name")) != str(target_name)
                    ):
                        continue
                    dedupe_key = (id(coordinator), home_id, str(candidate_id))
                    if dedupe_key in seen:
                        continue
                    seen.add(dedupe_key)
                    matches.append((coordinator, home_id, candidate))

    if not matches:
        raise HomeAssistantError("Matching schedule not found")
    if len(matches) > 1:
        raise HomeAssistantError(
            "More than one schedule matches; specify schedule_id or home_id"
        )

    coordinator, home_id, schedule = matches[0]
    client = getattr(coordinator, "client", None)
    if not isinstance(client, MigoThermostatClient):
        raise HomeAssistantError("MiGo schedule sync is not available")

    merged = dict(schedule)
    merged.update(schedule_override)
    payload = build_sync_schedule_payload(
        merged,
        home_id=home_id,
        app_identifier=client.app_identifier,
        schedule_id=str(schedule.get("id")),
    )
    try:
        await client.async_sync_home_schedule(payload)
    except RequestUnauthorizedException:
        raise
    except ApiException as ex:
        _LOGGER.debug("Unable to sync schedule (%s)", type(ex).__name__)
        raise HomeAssistantError("Unable to sync schedule") from ex

    await coordinator.async_request_refresh()


async def async_register_services(hass: HomeAssistant) -> None:
    """Register the integration's services once."""

    if hass.services.has_service(DOMAIN, SERVICE_SYNC_SCHEDULE):
        return

    async def _handle_sync_schedule(call: ServiceCall) -> None:
        await async_sync_schedule(hass, dict(call.data))

    hass.services.async_register(
        DOMAIN,
        SERVICE_SYNC_SCHEDULE,
        _handle_sync_schedule,
        schema=SYNC_SCHEDULE_SCHEMA,
    )
