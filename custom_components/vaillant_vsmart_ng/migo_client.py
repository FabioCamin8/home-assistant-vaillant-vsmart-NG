"""MiGo / Vaillant settings API extensions.

The upstream ThermostatClient covers the vSMART thermostat endpoints. The MiGo
Android app additionally uses the Vaillant "settings" API (also consumed by
settings.migo-thermostat.com) for the heating curve, heating type, heating
algorithm, PID period, DHW configuration and home-level settings.

All endpoints here were extracted from the APK's native Netatmo home API and
the settings web application it opens in a WebView. Auth, token refresh and
retries are inherited from ThermostatClient.
"""

from __future__ import annotations

import logging
from typing import Any

from vaillant_netatmo_api_ng import (
    Home,
    HomeStatus,
    NonOkResponseException,
    RequestClientException,
    ThermostatClient,
)
from vaillant_netatmo_api_ng.errors import client_error_handler
from vaillant_netatmo_api_ng.homestatus import parse_home_status_snapshot

from .migo_features import (
    DHW_CONTROL_OPTIONS,
    HEATING_ALGORITHM_OPTIONS,
    HEATING_TYPE_OPTIONS,
    extract_module_statuses,
    extract_room_heating_power,
    extract_room_statuses,
    heating_curve_to_api,
    hysteresis_to_api,
    pid_period_api_from_minutes,
)

_HOMES_DATA_PATH = "api/homesdata"
_HOME_CONFIGS_PATH = "syncapi/v1/getconfigs"
_READONLY_DEVICE_STATE_PATH = "syncapi/v1/getreadonlydevicestate"
_SET_CONFIGS_PATH = "syncapi/v1/setconfigs"
_SET_HOME_DATA_PATH = "api/sethomedata"
_CHANGE_HEATING_CURVE_PATH = "api/changeheatingcurve"
_SET_HEATING_SYSTEM_PATH = "api/setheatingsystem"
_CHANGE_HEATING_ALGO_PATH = "api/changeheatingalgo"
_CHANGE_PID_PERIOD_PATH = "api/changepidperiod"
_SET_ROOM_MEASURE_OFFSET_PATH = "api/setroommeasureoffset"
_CHANGE_DEVICE_BEHAVIOR_PATH = "api/changedevicebehavior"
_SET_STATE_PATH = "syncapi/v1/setstate"
_SWITCH_HOME_SCHEDULE_PATH = "api/switchhomeschedule"
_SYNC_HOME_SCHEDULE_PATH = "api/synchomeschedule"
_API_HOST = "https://app.netatmo.net/"

# Default for the upstream Vaillant vSMART client. The native SDBG app sends
# app_thermostat_sdbg, so the client derives that value from its client id.
_APP_IDENTIFIER = "app_thermostat_vaillant"
_APP_IDENTIFIER_SDBG = "app_thermostat_sdbg"

_LOGGER = logging.getLogger(__name__)


def app_identifier_for_client(client_id: str | None) -> str:
    """Return the native app identifier for the configured OAuth client."""

    if client_id and "sdbg" in client_id.lower():
        return _APP_IDENTIFIER_SDBG
    return _APP_IDENTIFIER


class MigoThermostatClient(ThermostatClient):
    """ThermostatClient extended with MiGo/Vaillant settings endpoints."""

    def __init__(self, client: Any, token_store: Any) -> None:
        """Initialize the HTTP client and derive the native app id."""

        super().__init__(client, token_store)
        self._app_identifier = app_identifier_for_client(
            getattr(token_store, "_client_id", None)
        )

    @property
    def app_identifier(self) -> str:
        """Return the app_identifier used by native MiGo API requests."""

        return self._app_identifier

    async def async_get_homes_data_with_raw(self) -> tuple[list[Home], list[dict[str, Any]]]:
        """Fetch homes and return both parsed Home objects and their raw dicts.

        The upstream Home model discards fields the vSMART API does not use.
        MiGo keeps home-level settings such as anticipation, heating type and
        the default manual-setpoint duration in that discarded data. The
        settings WebView reads the heating curve, algorithm and PID period from
        a per-home ``detailed_config`` homesdata request; that request is
        merged into each raw home here.
        """

        data = {
            "app_type": self.app_identifier,
            "app_identifier": self.app_identifier,
            "sync_measurements": True,
        }
        body = await self._post(_HOMES_DATA_PATH, json=data)
        if body.get("status") != "ok":
            raise NonOkResponseException(
                "Unknown response error. Check the log for more details.",
                path=_HOMES_DATA_PATH,
                data=data,
                body=body,
            )

        payload = body.get("body")
        raw_homes = payload.get("homes") if isinstance(payload, dict) else None
        if not isinstance(raw_homes, list):
            raw_homes = []

        homes: list[Home] = []
        raw_dicts: list[dict[str, Any]] = []
        for raw_home in raw_homes:
            if not isinstance(raw_home, dict):
                continue
            raw_dicts.append(raw_home)
            try:
                homes.append(Home(**raw_home))
            except TypeError:
                # A malformed home must not discard the other homes.
                continue

        for raw_home in raw_dicts:
            home_id = raw_home.get("id")
            if not isinstance(home_id, str) or not home_id:
                continue
            try:
                detailed_body = await self._post(
                    _HOMES_DATA_PATH,
                    json={"home_id": home_id, "detailed_config": True},
                )
            except (RequestClientException, NonOkResponseException):
                _LOGGER.debug("MiGo detailed homesdata unavailable")
                continue
            if (
                not isinstance(detailed_body, dict)
                or detailed_body.get("status") != "ok"
            ):
                _LOGGER.debug("MiGo detailed homesdata unavailable")
                continue
            detailed_payload = detailed_body.get("body")
            detailed_homes = (
                detailed_payload.get("homes")
                if isinstance(detailed_payload, dict)
                else None
            )
            if not isinstance(detailed_homes, list):
                continue
            for detailed_home in detailed_homes:
                if (
                    isinstance(detailed_home, dict)
                    and detailed_home.get("id") == home_id
                ):
                    raw_home.update(detailed_home)
                    break
        return homes, raw_dicts

    async def async_get_home_config(self, home_id: str) -> dict[str, Any]:
        """Fetch /syncapi/v1/getconfigs and return its body.

        The body holds the per-module settings (heating curve slope, heating
        algorithm, hysteresis, PID period, DHW setpoint, ...) plus room and
        home data.
        """

        data = {"home_id": home_id}
        try:
            body = await self._post(_HOME_CONFIGS_PATH, json=data)
        except RequestClientException as ex:
            if not self._method_not_allowed(ex):
                raise
            body = await self._get_sync(
                _HOME_CONFIGS_PATH, {"home_id": home_id}
            )
        payload = body.get("body")
        return payload if isinstance(payload, dict) else {}

    async def async_get_readonly_device_states(self) -> list[dict[str, Any]]:
        """Fetch /syncapi/v1/getreadonlydevicestate modules.

        The MiGo settings web app merges these module records into the
        getconfigs modules; this is the other source of heating-curve and
        algorithm values.
        """

        try:
            body = await self._post(_READONLY_DEVICE_STATE_PATH, json={})
        except RequestClientException as ex:
            if not self._method_not_allowed(ex):
                raise
            body = await self._get_sync(_READONLY_DEVICE_STATE_PATH)
        payload = body.get("body")
        modules: Any
        if isinstance(payload, dict):
            modules = payload.get("modules")
            if modules is None and isinstance(payload.get("data"), dict):
                modules = payload["data"].get("modules")
        elif isinstance(payload, list):
            modules = payload
        else:
            modules = None
        if not isinstance(modules, list):
            return []
        return [module for module in modules if isinstance(module, dict)]

    @staticmethod
    def _method_not_allowed(ex: RequestClientException) -> bool:
        """Return whether the failed POST failed with HTTP 405."""

        response = ex.response
        return (
            isinstance(response, dict)
            and response.get("status_code") == 405
        )

    async def _get_sync(
        self, path: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Fallback GET for sync reads that reject POST with 405.

        A JSON content type makes the inherited ThermostatAuth attach the
        Bearer token instead of the legacy form access_token.
        """

        with client_error_handler():
            response = await self._client.get(
                f"{_API_HOST}{path}",
                params=params,
                headers={"content-type": "application/json"},
                auth=self._auth,
                timeout=15.0,
            )
            response.raise_for_status()
            return response.json()

    async def async_get_home_status_with_power(
        self, home_id: str
    ) -> tuple[HomeStatus, dict[str, float]]:
        """Fetch homestatus once and also extract per-room heating_power_request.

        RoomStatus intentionally keeps the upstream vSMART fields. MiGo also
        exposes heating_power_request (0-100 %) per room; it is a current
        value only, not a historical measurement.
        """

        snapshot, power, _, _ = await self.async_get_home_status_details(home_id)
        return snapshot, power

    async def async_get_home_status_details(
        self, home_id: str
    ) -> tuple[
        HomeStatus,
        dict[str, float],
        dict[str, dict[str, Any]],
        dict[str, dict[str, Any]],
    ]:
        """Fetch homestatus once and return validated and raw status records.

        Returns the upstream HomeStatus plus per-room heating power, raw room
        records (humidity, reachability, ...) and raw module records
        (boiler_error, ebus_error, wifi_strength, water_pressure, ...).
        """

        response = await self._async_get_home_status_response(home_id)
        snapshot = parse_home_status_snapshot(response, home_id)
        return (
            snapshot,
            extract_room_heating_power(response, home_id),
            extract_room_statuses(response, home_id),
            extract_module_statuses(response, home_id),
        )

    async def async_set_home_therm_mode(
        self,
        home_id: str,
        mode: str,
        endtime: int | None = None,
    ) -> None:
        """Set the home therm_mode and reset temperature_control_mode to heating."""

        data = {
            "home": {
                "id": home_id,
                "temperature_control_mode": "heating",
                "therm_mode": mode,
                "therm_mode_endtime": endtime,
            }
        }
        await self._post_checked(_SET_HOME_DATA_PATH, data)

    async def async_set_temperature_control_mode(
        self, home_id: str, mode: str
    ) -> None:
        """Set the home temperature_control_mode without touching therm_mode."""

        data = {"home": {"id": home_id, "temperature_control_mode": mode}}
        await self._post_checked(_SET_HOME_DATA_PATH, data)

    async def async_set_room_state(
        self,
        home_id: str,
        room_id: str,
        mode: str,
        temperature: float | None = None,
        end_time: int | None = None,
    ) -> None:
        """Set a room's raw setpoint mode (home/manual/hg/max/off).

        The upstream ThermSetpointMode enum only covers home and manual; the
        MiGo quick actions also use the room-level "hg" mode.
        """

        room: dict[str, Any] = {
            "id": room_id,
            "therm_setpoint_mode": mode,
        }
        if temperature is not None:
            room["therm_setpoint_temperature"] = temperature
        if end_time is not None:
            room["therm_setpoint_end_time"] = end_time
        data = {
            "app_identifier": self.app_identifier,
            "home": {"id": home_id, "rooms": [room]},
        }
        await self._post_checked(_SET_STATE_PATH, data)

    async def async_switch_home_schedule(
        self, home_id: str, schedule_id: str
    ) -> None:
        """Switch the active MiGo schedule for a home."""

        data = {"home_id": home_id, "schedule_id": schedule_id}
        await self._post_checked(_SWITCH_HOME_SCHEDULE_PATH, data)

    async def async_sync_home_schedule(self, payload: dict[str, Any]) -> None:
        """Save an existing heating or event schedule."""

        await self._post_checked(_SYNC_HOME_SCHEDULE_PATH, payload)

    async def async_set_heating_curve(self, device_id: str, slope: float) -> None:
        """Set the heating curve (UI 0.0-5.0, API 0-50)."""

        data = {"device_id": device_id, "slope": heating_curve_to_api(slope)}
        await self._post_checked(_CHANGE_HEATING_CURVE_PATH, data)

    async def async_reset_heating_curve(self, device_id: str) -> None:
        """Reset the heating curve to the app's automatic/default value."""

        data = {"device_id": device_id, "reset": True}
        await self._post_checked(_CHANGE_HEATING_CURVE_PATH, data)

    async def async_set_heating_type(self, device_id: str, heating_type: str) -> None:
        """Set the heating type (radiator, subfloor or unknown)."""

        if heating_type not in HEATING_TYPE_OPTIONS:
            raise ValueError(f"Unsupported heating type: {heating_type}")
        data = {"device_id": device_id, "heating_type": heating_type}
        await self._post_checked(_SET_HEATING_SYSTEM_PATH, data)

    async def async_set_heating_algorithm(
        self, device_id: str, algorithm: str
    ) -> None:
        """Select the simple hysteresis or PID heating algorithm."""

        if algorithm not in HEATING_ALGORITHM_OPTIONS:
            raise ValueError(f"Unsupported heating algorithm: {algorithm}")
        data = {"device_id": device_id, "algo_type": algorithm}
        await self._post_checked(_CHANGE_HEATING_ALGO_PATH, data)

    async def async_set_hysteresis(self, device_id: str, hysteresis: float) -> None:
        """Set the hysteresis threshold and select the simple algorithm."""

        data = {
            "device_id": device_id,
            "algo_type": "simple_algo",
            "algo_params": {"high_deadband": hysteresis_to_api(hysteresis)},
        }
        await self._post_checked(_CHANGE_HEATING_ALGO_PATH, data)

    async def async_set_pid_period(self, device_id: str, minutes: float) -> None:
        """Set the PID minimum heating time (2-7 minutes)."""

        period = pid_period_api_from_minutes(minutes)
        data = {"device_id": device_id, "period": period}
        await self._post_checked(_CHANGE_PID_PERIOD_PATH, data)

    async def async_set_dhw_temperature(
        self, home_id: str, module_id: str, temperature: float
    ) -> None:
        """Set the DHW setpoint via /syncapi/v1/setconfigs."""

        data = {
            "home_id": home_id,
            "home": {
                "modules": [
                    {"id": module_id, "dhw_setpoint_temperature": temperature}
                ]
            },
        }
        await self._post_checked(_SET_CONFIGS_PATH, data)

    async def async_set_dhw_always_on(
        self, home_id: str, module_id: str, enabled: bool
    ) -> None:
        """Keep DHW production always on, overriding the schedule."""

        data = {
            "home_id": home_id,
            "home": {"modules": [{"id": module_id, "dhw_always_on": enabled}]},
        }
        await self._post_checked(_SET_CONFIGS_PATH, data)

    async def async_set_dhw_control(
        self, home_id: str, module_id: str, control: str
    ) -> None:
        """Set the DHW storage mode (water_tank or instantaneous)."""

        if control not in DHW_CONTROL_OPTIONS:
            raise ValueError(f"Unsupported DHW control: {control}")
        data = {
            "home": {
                "id": home_id,
                "modules": [{"id": module_id, "dhw_control": control}],
            }
        }
        await self._post_checked(_SET_HOME_DATA_PATH, data)

    async def async_set_anticipation(self, home_id: str, enabled: bool) -> None:
        """Enable or disable heating anticipation."""

        data = {"home": {"id": home_id, "anticipation": enabled}}
        await self._post_checked(_SET_HOME_DATA_PATH, data)

    async def async_set_default_setpoint_duration(
        self, home_id: str, minutes: int
    ) -> None:
        """Set the default manual-setpoint duration via /api/sethomedata."""

        data = {
            "home": {
                "id": home_id,
                "therm_setpoint_default_duration": minutes,
            }
        }
        await self._post_checked(_SET_HOME_DATA_PATH, data)

    async def async_set_room_temperature_offset(
        self, home_id: str, room_id: str, offset: float
    ) -> None:
        """Set the per-room temperature offset used by the MiGo app."""

        data = [
            {
                "room_id": room_id,
                "home_id": home_id,
                "data_type": "temperature",
                "device_type": "NAVaillant",
                "offset": offset,
            }
        ]
        await self._post_checked(_SET_ROOM_MEASURE_OFFSET_PATH, data)

    async def async_set_relay_polarity(
        self, device_id: str, inverted: bool
    ) -> None:
        """Set the relay polarity (the app's "Polarity" device behaviour)."""

        data = {
            "device_id": device_id,
            "relay_inv_en": "1" if inverted else "0",
        }
        await self._post_checked(_CHANGE_DEVICE_BEHAVIOR_PATH, data)

    async def _post_checked(self, path: str, data: Any) -> None:
        """POST JSON and turn logical API errors into NonOkResponseException."""

        body = await self._post(path, json=data)
        self._raise_for_errors(body, path, data)

    @staticmethod
    def _raise_for_errors(body: dict[str, Any], path: str, data: Any) -> None:
        """Raise when a 200 response still reports logical errors."""

        errors = body.get("errors")
        if not errors:
            payload = body.get("body")
            if isinstance(payload, dict):
                errors = payload.get("errors")
        if errors:
            raise NonOkResponseException(
                "The API accepted the request but reported errors.",
                path=path,
                data=data,
                errors=errors,
            )
