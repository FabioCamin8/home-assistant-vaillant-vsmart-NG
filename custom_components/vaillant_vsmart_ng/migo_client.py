"""MiGo / Vaillant settings API extensions.

The upstream ThermostatClient covers the vSMART thermostat endpoints. MiGo
accounts additionally expose the Vaillant settings API for the heating curve,
heating type, heating algorithm, PID period, DHW configuration and home-level
settings, plus the Netatmo home-schedule endpoints.

Auth, token refresh and retries are inherited from ThermostatClient.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from vaillant_netatmo_api_ng import (
    ApiException,
    Home,
    HomeStatus,
    NonOkResponseException,
    RequestBackoffException,
    RequestClientException,
    RequestUnauthorizedException,
    ThermostatClient,
)
from vaillant_netatmo_api_ng.errors import client_error_handler
from vaillant_netatmo_api_ng.homestatus import parse_home_status_snapshot

from .migo_features import (
    extract_module_statuses,
    extract_room_heating_power,
    extract_room_statuses,
)

_HOMES_DATA_PATH = "api/homesdata"
_HOME_CONFIGS_PATH = "syncapi/v1/getconfigs"
_READONLY_DEVICE_STATE_PATH = "syncapi/v1/getreadonlydevicestate"
_API_HOST = "https://app.netatmo.net/"

# Default for vSMART clients. MiGo (user prefix "sdbg") requests use
# app_thermostat_sdbg, so the value is derived from the configured client id.
_APP_IDENTIFIER = "app_thermostat_vaillant"
_APP_IDENTIFIER_SDBG = "app_thermostat_sdbg"

# Settings reads (detailed homesdata, getconfigs) change rarely; refresh them
# at most this often instead of on every five-minute coordinator refresh.
SETTINGS_MAX_AGE = 30 * 60
# After HTTP 429 on an optional read, skip the optional reads for this long,
# doubling on each further 429 up to the maximum.
RATE_LIMIT_BACKOFF = 5 * 60
RATE_LIMIT_BACKOFF_MAX = 60 * 60

_LOGGER = logging.getLogger(__name__)


def is_migo_client_id(client_id: str | None) -> bool:
    """Return whether the configured OAuth client id belongs to MiGo."""

    return bool(client_id) and "sdbg" in client_id.lower()


def app_identifier_for_client(client_id: str | None) -> str:
    """Return the app identifier for the configured OAuth client."""

    if is_migo_client_id(client_id):
        return _APP_IDENTIFIER_SDBG
    return _APP_IDENTIFIER


class MigoThermostatClient(ThermostatClient):
    """ThermostatClient extended with MiGo/Vaillant settings endpoints."""

    def __init__(self, client: Any, token_store: Any) -> None:
        """Initialize the HTTP client and derive the app identifier."""

        super().__init__(client, token_store)
        self._app_identifier = app_identifier_for_client(
            getattr(token_store, "_client_id", None)
        )
        self._settings_cache: dict[tuple[str, str], tuple[float, Any]] = {}
        self._backoff_until = 0.0
        self._backoff_delay = 0.0

    @property
    def app_identifier(self) -> str:
        """Return the app_identifier sent with MiGo API requests."""

        return self._app_identifier

    def invalidate_settings(self) -> None:
        """Drop cached settings reads so the next refresh fetches them again."""

        self._settings_cache.clear()

    def _cached_setting(self, kind: str, home_id: str) -> Any | None:
        entry = self._settings_cache.get((kind, home_id))
        if entry is None or time.monotonic() - entry[0] >= SETTINGS_MAX_AGE:
            return None
        return entry[1]

    def _last_setting(self, kind: str, home_id: str) -> Any | None:
        """Return the last successful read of this kind, however old."""

        entry = self._settings_cache.get((kind, home_id))
        return None if entry is None else entry[1]

    def _store_setting(self, kind: str, home_id: str, value: Any) -> None:
        self._settings_cache[(kind, home_id)] = (time.monotonic(), value)
        self._backoff_delay = 0.0

    def _rate_limited(self) -> bool:
        return time.monotonic() < self._backoff_until

    def _note_rate_limited(self) -> None:
        self._backoff_delay = min(
            max(self._backoff_delay * 2, RATE_LIMIT_BACKOFF), RATE_LIMIT_BACKOFF_MAX
        )
        self._backoff_until = time.monotonic() + self._backoff_delay
        _LOGGER.debug(
            "MiGo optional reads rate limited; pausing them for %d s",
            self._backoff_delay,
        )

    async def async_get_homes_data_with_raw(self) -> tuple[list[Home], list[dict[str, Any]]]:
        """Fetch homes and return both parsed Home objects and their raw dicts.

        The upstream Home model discards fields the vSMART API does not use.
        MiGo keeps home-level settings such as anticipation, heating type and
        the default manual-setpoint duration in that discarded data. The heating
        curve, algorithm and PID period are returned by a per-home
        ``detailed_config`` homesdata request; that request is merged into each
        raw home here.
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
            detailed_home = self._cached_setting("detailed", home_id)
            if detailed_home is None:
                detailed_home = await self._async_get_detailed_home(home_id)
                if detailed_home is None:
                    # Optional read failed: keep the base data and the last
                    # good detailed record, if any; retry at the next refresh.
                    detailed_home = self._last_setting("detailed", home_id)
                    if detailed_home is None:
                        continue
                else:
                    self._store_setting("detailed", home_id, detailed_home)
            _merge_detailed_home(raw_home, detailed_home)
        return homes, raw_dicts

    async def _async_get_detailed_home(self, home_id: str) -> dict[str, Any] | None:
        """Fetch one home's detailed_config homesdata record, or None.

        The read is optional: any failure except an authentication error
        returns None so the base homesdata refresh still succeeds.
        """

        if self._rate_limited():
            return None
        try:
            detailed_body = await self._post(
                _HOMES_DATA_PATH,
                json={"home_id": home_id, "detailed_config": True},
            )
        except RequestUnauthorizedException:
            raise
        except RequestBackoffException:
            self._note_rate_limited()
            return None
        except (ApiException, NonOkResponseException, ValueError) as ex:
            # ValueError covers a body that is not valid JSON.
            _LOGGER.debug("MiGo detailed homesdata unavailable (%s)", type(ex).__name__)
            return None
        if not isinstance(detailed_body, dict) or detailed_body.get("status") != "ok":
            _LOGGER.debug("MiGo detailed homesdata unavailable")
            return None
        detailed_payload = detailed_body.get("body")
        detailed_homes = (
            detailed_payload.get("homes") if isinstance(detailed_payload, dict) else None
        )
        for detailed_home in detailed_homes if isinstance(detailed_homes, list) else []:
            if isinstance(detailed_home, dict) and detailed_home.get("id") == home_id:
                if not _valid_collections(detailed_home):
                    _LOGGER.debug("MiGo detailed homesdata has an unexpected shape")
                    return None
                return detailed_home
        return None

    async def async_get_home_config(self, home_id: str) -> dict[str, Any]:
        """Fetch /syncapi/v1/getconfigs and return its body.

        The body holds the per-module settings (heating curve slope, heating
        algorithm, hysteresis, PID period, DHW setpoint, ...) plus room and
        home data.

        Only a valid response is cached. When a read fails or is paused after
        HTTP 429, the last good response is returned if there is one;
        otherwise the error is raised.
        """

        cached = self._cached_setting("configs", home_id)
        if cached is not None:
            return cached
        last = self._last_setting("configs", home_id)
        try:
            if self._rate_limited():
                raise NonOkResponseException(
                    "MiGo settings reads paused after HTTP 429", path=_HOME_CONFIGS_PATH
                )
            try:
                body = await self._post(_HOME_CONFIGS_PATH, json={"home_id": home_id})
            except RequestClientException as ex:
                if not self._method_not_allowed(ex):
                    raise
                body = await self._get_sync(_HOME_CONFIGS_PATH, {"home_id": home_id})
            payload = _valid_home_config(body, home_id)
        except RequestUnauthorizedException:
            raise
        except (ApiException, NonOkResponseException, ValueError) as ex:
            if isinstance(ex, RequestBackoffException):
                self._note_rate_limited()
            if last is None:
                raise
            _LOGGER.debug("MiGo getconfigs unavailable (%s); using last data", type(ex).__name__)
            return last
        self._store_setting("configs", home_id, payload)
        return payload

    async def async_get_readonly_device_states(self) -> list[dict[str, Any]]:
        """Fetch /syncapi/v1/getreadonlydevicestate modules.

        The MiGo settings web app merges these module records into the
        getconfigs modules; this is the other source of heating-curve and
        algorithm values.
        """

        if self._rate_limited():
            return []
        try:
            try:
                body = await self._post(_READONLY_DEVICE_STATE_PATH, json={})
            except RequestClientException as ex:
                if not self._method_not_allowed(ex):
                    raise
                body = await self._get_sync(_READONLY_DEVICE_STATE_PATH)
        except RequestBackoffException:
            # Covers a 429 on the POST and on the GET fallback.
            self._note_rate_limited()
            raise
        modules = _valid_readonly_modules(body)
        # Only a validated response counts as a successful optional read.
        self._backoff_delay = 0.0
        return modules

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


def _merge_detailed_home(raw_home: dict[str, Any], detailed_home: dict[str, Any]) -> None:
    """Add detailed_config fields to a fresh raw home without overriding it.

    The detailed record may be cached, so fields the fresh base homesdata
    already has (mode, schedules, ...) always win; modules are merged by id.
    """

    for key, value in detailed_home.items():
        if key == "modules" and isinstance(value, list):
            modules = raw_home.setdefault("modules", [])
            by_id = {
                module.get("id"): module for module in modules if isinstance(module, dict)
            }
            for detailed_module in value:
                if not isinstance(detailed_module, dict):
                    continue
                module = by_id.get(detailed_module.get("id"))
                if module is None:
                    modules.append(dict(detailed_module))
                    continue
                for module_key, module_value in detailed_module.items():
                    module.setdefault(module_key, module_value)
        elif key not in raw_home:
            raw_home[key] = value


def _valid_collections(record: dict[str, Any]) -> bool:
    """Return whether the record's modules/rooms, when present, are lists."""

    return all(
        key not in record or isinstance(record[key], list)
        for key in ("modules", "rooms")
    )


def _valid_home_config(body: Any, home_id: str) -> dict[str, Any]:
    """Return the getconfigs body, or raise if it is unusable for this home.

    A sparse home is accepted; an empty one, one for another home id, or one
    whose modules/rooms are not lists is not.
    """

    payload = body.get("body") if isinstance(body, dict) else None
    home = payload.get("home") if isinstance(payload, dict) else None
    if (
        not isinstance(home, dict)
        or body.get("status", "ok") != "ok"
        or body.get("error")
        or body.get("errors")
        or not home
        or home.get("id", home_id) != home_id
        or not _valid_collections(home)
    ):
        raise NonOkResponseException(
            "Invalid MiGo getconfigs response", path=_HOME_CONFIGS_PATH
        )
    return payload


def _valid_readonly_modules(body: Any) -> list[dict[str, Any]]:
    """Return the getreadonlydevicestate modules, or raise if unusable.

    Accepted shapes: ``body.modules``, ``body.data.modules`` or ``body`` as
    the module list. A body without modules is a valid empty result; a
    non-OK status, ``error``/``errors`` or a non-list modules value is not.
    """

    payload = body.get("body") if isinstance(body, dict) else None
    modules: Any = None
    valid = (
        isinstance(body, dict)
        and body.get("status", "ok") == "ok"
        and not body.get("error")
        and not body.get("errors")
    )
    if valid and isinstance(payload, list):
        modules = payload
    elif valid and isinstance(payload, dict):
        container = payload
        if "modules" not in payload and isinstance(payload.get("data"), dict):
            container = payload["data"]
        modules = container.get("modules", [])
    if not isinstance(modules, list):
        raise NonOkResponseException(
            "Invalid MiGo getreadonlydevicestate response",
            path=_READONLY_DEVICE_STATE_PATH,
        )
    return [module for module in modules if isinstance(module, dict)]
