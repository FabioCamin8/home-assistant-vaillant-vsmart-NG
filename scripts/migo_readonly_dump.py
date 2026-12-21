#!/usr/bin/env python3
"""Dump MiGo/Netatmo read-only data with identifiers redacted.

This script never calls a write endpoint. It obtains a password-grant token
requesting only the read_thermostat scope, reads the same endpoints used by
the MiGo app/settings WebView, and writes a JSON file with stable anonymous
tokens instead of account, home, room, module, MAC or serial identifiers.

Share the resulting JSON (after reviewing it) to let someone inspect the
actual endpoint/field coverage without receiving account credentials or a
usable access token.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import os
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

API_HOST = "https://app.netatmo.net"
TOKEN_PATH = "/oauth2/token"
TOKEN_FIELDS = {"access_token", "refresh_token", "token", "id_token"}
ID_KEYS = {
    "id",
    "_id",
    "home_id",
    "room_id",
    "module_id",
    "device_id",
    "bridge",
    "station_id",
    "schedule_id",
    "module_ids",
    "modules_bridged",
    "boiler_id",
    "parent_id",
    "module_history",
    "$oid",
    "modules",
    "therm_relay",
}
NAME_KEYS = {
    "name",
    "home_name",
    "room_name",
    "module_name",
    "station_name",
    "user_name",
    "contact_service_name",
    "first_name",
    "last_name",
}
EMAIL_KEYS = {
    "mail",
    "email",
    "contact_service_email",
    "username",
    "login",
}
LOCATION_KEYS = {
    "lat",
    "lon",
    "latitude",
    "longitude",
    "location",
    "place",
    "coords",
    "coordinates",
    "altitude",
    "city",
    "street",
    "zip",
    "country",
    "country_name",
    "continent",
    "timezone",
    "address",
}
SECRET_KEYS = TOKEN_FIELDS | {
    "client_secret",
    "password",
    "secret",
    "oem_serial",
    "boiler_oem_serial",
    "serial",
    "serial_number",
    "mac",
    "mac_address",
    "wifi_mac",
    "invitation_code",
    "invitation_url",
}
READ_MEASURE_TYPES = (
    "sum_boiler_on,sum_boiler_off,sum_energy_gaz_heating,"
    "sum_energy_gaz_hot_water,sum_energy_elec_heating,sum_energy_elec_hot_water"
)


class Redactor:
    """Replace identifiers, names and locations with stable anonymous tokens."""

    def __init__(self) -> None:
        """Initialize empty token maps."""

        self._maps: dict[str, dict[str, str]] = defaultdict(dict)
        self._counters: dict[str, int] = defaultdict(int)

    def _token(self, category: str, value: Any) -> str:
        """Return a stable token for one original value."""

        key = str(value)
        if key not in self._maps[category]:
            self._counters[category] += 1
            self._maps[category][key] = f"{category}_{self._counters[category]}"
        return self._maps[category][key]

    def _id_value(self, value: Any, key: str) -> Any:
        """Redact an ID-shaped value while preserving relationships."""

        if isinstance(value, list):
            return [self._id_value(item, key) for item in value]
        if isinstance(value, dict):
            return {
                self._token("id", dict_key): self._id_value(item, key)
                for dict_key, item in value.items()
            }
        return self._token("id", value) if value is not None else None

    def redact(self, value: Any, key: str | None = None) -> Any:
        """Return a redacted copy of a JSON-like value."""

        if isinstance(value, dict):
            result: dict[str, Any] = {}
            for item_key, item_value in value.items():
                if item_key in SECRET_KEYS:
                    result[item_key] = "[redacted]"
                elif item_key in ID_KEYS or item_key.endswith("_id"):
                    result[item_key] = (
                        self.redact(item_value, item_key)
                        if isinstance(item_value, dict)
                        or (
                            isinstance(item_value, list)
                            and any(
                                isinstance(item, dict) for item in item_value
                            )
                        )
                        else self._id_value(item_value, item_key)
                    )
                elif item_key in NAME_KEYS:
                    result[item_key] = (
                        self._token("name", item_value)
                        if item_value is not None
                        else None
                    )
                elif item_key in EMAIL_KEYS:
                    result[item_key] = (
                        self._token("email", item_value)
                        if item_value is not None
                        else None
                    )
                elif item_key in LOCATION_KEYS:
                    result[item_key] = (
                        self.redact(item_value, item_key)
                        if item_key == "place" and isinstance(item_value, dict)
                        else "[redacted]"
                    )
                elif item_key == "house_models" and isinstance(item_value, dict):
                    result[item_key] = {
                        self._token("id", model_id): self.redact(
                            model_data, item_key
                        )
                        for model_id, model_data in item_value.items()
                    }
                elif item_key == "capabilities" and isinstance(item_value, list):
                    result[item_key] = [
                        {
                            capability_key: (
                                capability_value
                                if capability_key == "name"
                                else self.redact(
                                    capability_value, capability_key
                                )
                            )
                            for capability_key, capability_value in capability.items()
                        }
                        if isinstance(capability, dict)
                        else self.redact(capability, item_key)
                        for capability in item_value
                    ]
                elif item_key == "linked_schedules":
                    if isinstance(item_value, list):
                        result[item_key] = [
                            {
                                label: self._id_value(schedule_id, item_key)
                                for label, schedule_id in entry.items()
                            }
                            if isinstance(entry, dict)
                            else self.redact(entry, item_key)
                            for entry in item_value
                        ]
                    elif isinstance(item_value, dict):
                        result[item_key] = {
                            label: self._id_value(schedule_id, item_key)
                            for label, schedule_id in item_value.items()
                        }
                    else:
                        result[item_key] = self.redact(item_value, item_key)
                else:
                    result[item_key] = self.redact(item_value, item_key)
            return result
        if isinstance(value, list):
            return [self.redact(item, key) for item in value]
        return value


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client-id", default=os.getenv("MIGO_CLIENT_ID"))
    parser.add_argument("--client-secret", default=os.getenv("MIGO_CLIENT_SECRET"))
    parser.add_argument("--username", default=os.getenv("MIGO_USERNAME"))
    parser.add_argument("--password", default=os.getenv("MIGO_PASSWORD"))
    parser.add_argument(
        "--user-prefix", default=os.getenv("MIGO_USER_PREFIX", "sdbg")
    )
    parser.add_argument(
        "--app-version", default=os.getenv("MIGO_APP_VERSION", "2.4.5.0")
    )
    parser.add_argument(
        "--app-identifier",
        default=os.getenv("MIGO_APP_IDENTIFIER"),
        help="Defaults to app_thermostat_<user-prefix>",
    )
    parser.add_argument(
        "--scope",
        default="read_thermostat",
        help="Requested OAuth scope; default is read-only",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("migo-readonly-dump.json"),
    )
    parser.add_argument(
        "--creds",
        type=Path,
        help="Optional KEY=VALUE credential file (for example migo-creds.txt)",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=1,
        help="History window for read-only getmeasure calls",
    )
    parser.add_argument(
        "--no-measure",
        action="store_true",
        help="Do not call getmeasure",
    )
    return parser


def load_creds_file(path: Path) -> dict[str, str]:
    """Read a simple KEY=VALUE credential file."""

    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key:
            values[key] = value
    return values


def _cli_has_option(option: str, argv: list[str] | None = None) -> bool:
    """Return whether the command line explicitly contains an option."""

    arguments = sys.argv[1:] if argv is None else argv
    return any(
        argument == option or argument.startswith(f"{option}=")
        for argument in arguments
    )


def apply_creds_file(
    args: argparse.Namespace,
    creds: dict[str, str],
    argv: list[str] | None = None,
) -> None:
    """Apply file values only where the command line did not override them."""

    mapping = {
        "client_id": "MIGO_CLIENT_ID",
        "client_secret": "MIGO_CLIENT_SECRET",
        "username": "MIGO_USERNAME",
        "password": "MIGO_PASSWORD",
        "user_prefix": "MIGO_USER_PREFIX",
        "app_version": "MIGO_APP_VERSION",
        "app_identifier": "MIGO_APP_IDENTIFIER",
        "scope": "MIGO_SCOPE",
    }
    for attribute, key in mapping.items():
        if _cli_has_option(f"--{attribute.replace('_', '-')}", argv):
            continue
        value = creds.get(key)
        if value:
            setattr(args, attribute, value)


def require_value(value: str | None, label: str, *, secret: bool = False) -> str:
    """Return a value or prompt for it without writing it to disk."""

    if value:
        return value
    if secret:
        return getpass.getpass(f"{label}: ")
    return input(f"{label}: ")


async def request_json(
    client: httpx.AsyncClient,
    method: str,
    path: str,
    *,
    headers: dict[str, str],
    json_body: Any = None,
    form_body: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Call one read endpoint and return JSON or an error marker."""

    try:
        response = await client.request(
            method,
            f"{API_HOST}{path}",
            headers=headers,
            json=json_body,
            data=form_body,
            params=params,
            timeout=30.0,
        )
    except httpx.HTTPError as err:
        return {"__error__": {"status": None, "type": type(err).__name__}}

    if response.status_code >= 400:
        return {"__error__": {"status": response.status_code}}
    try:
        return response.json()
    except ValueError:
        return {"__error__": {"status": response.status_code, "type": "non_json"}}


async def read_post_or_get(
    client: httpx.AsyncClient,
    path: str,
    *,
    headers: dict[str, str],
    json_body: dict[str, Any] | None,
    params: dict[str, Any] | None,
) -> dict[str, Any]:
    """POST JSON like the native app and fall back to GET on HTTP 405."""

    result = await request_json(
        client, "POST", path, headers=headers, json_body=json_body
    )
    if result.get("__error__", {}).get("status") != 405:
        return result
    return await request_json(
        client, "GET", path, headers=headers, params=params
    )


def find_measure_pairs(homes_data: dict[str, Any]) -> list[tuple[str, str]]:
    """Return (gateway, thermostat) pairs from raw homesdata."""

    pairs: list[tuple[str, str]] = []
    homes = (homes_data.get("body") or {}).get("homes") or []
    for home in homes:
        if not isinstance(home, dict):
            continue
        modules = [module for module in home.get("modules", []) if isinstance(module, dict)]
        gateways = [
            module.get("id")
            for module in modules
            if module.get("type") == "NAVaillant" and module.get("id")
        ]
        thermostats = [
            module.get("id")
            for module in modules
            if module.get("type") == "NAThermVaillant" and module.get("id")
        ]
        for gateway in gateways:
            for thermostat in thermostats:
                pairs.append((gateway, thermostat))
    return pairs


def find_home_module_ids(
    home: dict[str, Any],
) -> tuple[list[str], list[str]]:
    """Return (gateway ids, thermostat ids) for one raw home."""

    modules = [module for module in home.get("modules", []) if isinstance(module, dict)]
    gateways = [
        module.get("id")
        for module in modules
        if module.get("type") == "NAVaillant" and module.get("id")
    ]
    thermostats = [
        module.get("id")
        for module in modules
        if module.get("type") == "NAThermVaillant" and module.get("id")
    ]
    return gateways, thermostats


async def probe_getconfigs_variants(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    home_id: str,
    gateway_id: str | None,
    thermostat_ids: list[str],
) -> dict[str, Any]:
    """Probe read-only getconfigs filters used by the native/web clients."""

    thermostat = thermostat_ids[0] if thermostat_ids else None
    module_ids = [module_id for module_id in (gateway_id, thermostat) if module_id]
    device_types = ["NAVaillant", "NAThermVaillant"]
    variants: dict[str, Any] = {}
    variants["post_device_types_list"] = await request_json(
        client,
        "POST",
        "/syncapi/v1/getconfigs",
        headers=headers,
        json_body={"home_id": home_id, "device_types": device_types},
    )
    variants["post_device_types_json"] = await request_json(
        client,
        "POST",
        "/syncapi/v1/getconfigs",
        headers=headers,
        json_body={
            "home_id": home_id,
            "device_types": json.dumps(device_types),
        },
    )
    variants["get_device_types_json"] = await request_json(
        client,
        "GET",
        "/syncapi/v1/getconfigs",
        headers=headers,
        params={
            "home_id": home_id,
            "device_types": json.dumps(device_types),
        },
    )
    variants["post_module_ids_list"] = await request_json(
        client,
        "POST",
        "/syncapi/v1/getconfigs",
        headers=headers,
        json_body={"home_id": home_id, "module_ids": module_ids},
    )
    variants["post_module_ids_json"] = await request_json(
        client,
        "POST",
        "/syncapi/v1/getconfigs",
        headers=headers,
        json_body={
            "home_id": home_id,
            "module_ids": json.dumps(module_ids),
        },
    )
    variants["get_module_ids_json"] = await request_json(
        client,
        "GET",
        "/syncapi/v1/getconfigs",
        headers=headers,
        params={
            "home_id": home_id,
            "module_ids": json.dumps(module_ids),
        },
    )
    return variants


async def probe_readonly_variants(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    home_id: str,
    gateway_id: str | None,
) -> dict[str, Any]:
    """Probe read-only getreadonlydevicestate parameters/paths."""

    station_id = gateway_id or ""
    variants: dict[str, Any] = {}
    for label, json_body in (
        ("post_station_id", {"station_id": station_id}),
        ("post_home_id", {"home_id": home_id}),
        (
            "post_station_home",
            {"station_id": station_id, "home_id": home_id},
        ),
    ):
        variants[label] = await request_json(
            client,
            "POST",
            "/syncapi/v1/getreadonlydevicestate",
            headers=headers,
            json_body=json_body,
        )
    variants["get_station_id"] = await request_json(
        client,
        "GET",
        "/syncapi/v1/getreadonlydevicestate",
        headers=headers,
        params={"station_id": station_id},
    )
    variants["get_home_id"] = await request_json(
        client,
        "GET",
        "/syncapi/v1/getreadonlydevicestate",
        headers=headers,
        params={"home_id": home_id},
    )
    variants["api_post_station_id"] = await request_json(
        client,
        "POST",
        "/api/getreadonlydevicestate",
        headers=headers,
        json_body={"station_id": station_id},
    )
    variants["api_get_station_id"] = await request_json(
        client,
        "GET",
        "/api/getreadonlydevicestate",
        headers=headers,
        params={"station_id": station_id},
    )
    return variants


async def fetch_legacy_thermostatsdata(
    client: httpx.AsyncClient, access_token: str
) -> dict[str, Any]:
    """Read the legacy vSMART device endpoint used by the integration."""

    try:
        response = await client.post(
            "https://api.netatmo.com/api/getthermostatsdata",
            data={
                "device_type": "NAVaillant",
                "data_amount": "app",
                "sync_device_id": "all",
                "access_token": access_token,
            },
            headers={"Accept": "*/*"},
            timeout=30.0,
        )
    except httpx.HTTPError as err:
        return {"__error__": {"status": None, "type": type(err).__name__}}
    if response.status_code >= 400:
        return {"__error__": {"status": response.status_code}}
    try:
        return response.json()
    except ValueError:
        return {"__error__": {"status": response.status_code, "type": "non_json"}}


async def dump(args: argparse.Namespace) -> dict[str, Any]:
    """Perform the read-only dump."""

    creds_path = args.creds
    if creds_path is None and Path("migo-creds.txt").exists():
        creds_path = Path("migo-creds.txt")
    if creds_path is not None:
        if not creds_path.exists():
            sys.stderr.write(f"Credential file not found: {creds_path}\n")
            raise SystemExit(2)
        apply_creds_file(args, load_creds_file(creds_path))

    client_id = require_value(args.client_id, "Client ID")
    client_secret = require_value(
        args.client_secret, "Client secret", secret=True
    )
    username = require_value(args.username, "MiGo username")
    password = require_value(args.password, "MiGo password", secret=True)
    user_prefix = args.user_prefix
    app_version = args.app_version
    app_identifier = args.app_identifier or (
        "app_thermostat_vaillant"
        if user_prefix == "vaillant"
        else f"app_thermostat_{user_prefix}"
    )
    scope = args.scope

    async with httpx.AsyncClient(timeout=30.0) as client:
        token_response = await client.post(
            f"{API_HOST}{TOKEN_PATH}",
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "grant_type": "password",
                "username": username,
                "password": password,
                "user_prefix": user_prefix,
                "app_version": app_version,
                "scope": scope,
            },
            timeout=30.0,
        )
        if token_response.status_code >= 400:
            sys.stderr.write(
                f"Authentication failed: HTTP {token_response.status_code}\n"
            )
            raise SystemExit(2)
        token = token_response.json()
        access_token = token.get("access_token")
        if not access_token:
            sys.stderr.write(
                "Authentication response contained no access token\n"
            )
            raise SystemExit(2)

        token_metadata = {
            "token_type": token.get("token_type"),
            "expires_in": token.get("expires_in"),
            "scope": token.get("scope"),
            "requested_scope": scope,
        }
        if token.get("scope") and "write_thermostat" in str(token["scope"]):
            sys.stderr.write(
                "WARNING: the token reports write_thermostat; this script still "
                "only calls read endpoints. Share the dump file, not the token.\n"
            )
        if not token.get("scope"):
            sys.stderr.write(
                "The token response did not report its scope; this script still "
                "only calls read endpoints. Share the dump file, not the token.\n"
            )

        headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
            "Accept": "*/*",
        }

        homes_data = await read_post_or_get(
            client,
            "/api/homesdata",
            headers=headers,
            json_body={
                "app_type": app_identifier,
                "app_identifier": app_identifier,
                "sync_measurements": True,
            },
            params={"sync_measurements": "true", "app_type": app_identifier},
        )

        output: dict[str, Any] = {
            "meta": {
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "api_host": API_HOST,
                "redaction": (
                    "IDs, names, emails, locations and secrets are replaced "
                    "with stable tokens or [redacted]."
                ),
                "token_metadata": token_metadata,
            },
            "homesdata": homes_data,
            "homes": [],
        }

        homes = (homes_data.get("body") or {}).get("homes") or []
        for home in homes:
            if not isinstance(home, dict) or not home.get("id"):
                continue
            home_id = home["id"]
            detailed = await request_json(
                client,
                "GET",
                "/api/homesdata",
                headers=headers,
                params={"home_id": home_id, "detailed_config": "true"},
            )
            gateways, thermostats = find_home_module_ids(home)
            gateway_id = gateways[0] if gateways else None
            configs = await read_post_or_get(
                client,
                "/syncapi/v1/getconfigs",
                headers=headers,
                json_body={"home_id": home_id},
                params={"home_id": home_id},
            )
            readonly = await read_post_or_get(
                client,
                "/syncapi/v1/getreadonlydevicestate",
                headers=headers,
                json_body={},
                params=None,
            )
            status = await read_post_or_get(
                client,
                "/syncapi/v1/homestatus",
                headers=headers,
                json_body={
                    "home_id": home_id,
                    "app_type": app_identifier,
                    "app_version": app_version,
                },
                params={
                    "home_id": home_id,
                    "app_type": app_identifier,
                    "app_version": app_version,
                },
            )
            users = await request_json(
                client,
                "POST",
                "/api/gethomeusers",
                headers=headers,
                json_body={"home_id": home_id},
            )
            config_variants = await probe_getconfigs_variants(
                client, headers, home_id, gateway_id, thermostats
            )
            readonly_variants = await probe_readonly_variants(
                client, headers, home_id, gateway_id
            )
            output["homes"].append(
                {
                    "home_id": home_id,
                    "homesdata_detailed": detailed,
                    "getconfigs": configs,
                    "getconfigs_variants": config_variants,
                    "getreadonlydevicestate": readonly,
                    "getreadonlydevicestate_variants": readonly_variants,
                    "homestatus": status,
                    "gethomeusers": users,
                }
            )

        output["getthermostatsdata_legacy"] = (
            await fetch_legacy_thermostatsdata(client, access_token)
        )
        output["getthermostatsdata_app"] = await request_json(
            client,
            "POST",
            "/api/getthermostatsdata",
            headers=headers,
            json_body={
                "device_type": "NAVaillant",
                "data_amount": "app",
                "sync_device_id": "all",
            },
        )

        if not args.no_measure:
            pairs = find_measure_pairs(homes_data)
            measurements = []
            date_begin = int(
                (datetime.now(timezone.utc).timestamp()) - args.days * 86400
            )
            for gateway, thermostat in pairs:
                measurements.append(
                    {
                        "gateway_id": gateway,
                        "thermostat_id": thermostat,
                        "data": await request_json(
                            client,
                            "POST",
                            "/api/getmeasure",
                            headers={
                                "Authorization": f"Bearer {access_token}",
                                "Accept": "*/*",
                            },
                            form_body={
                                "device_id": gateway,
                                "module_id": thermostat,
                                "scale": "1day",
                                "type": READ_MEASURE_TYPES,
                                "date_begin": date_begin,
                            },
                        ),
                    }
                )
            output["measurements"] = measurements

    redactor = Redactor()
    return redactor.redact(output)


async def async_main() -> int:
    """Parse arguments and run the dump."""

    args = build_parser().parse_args()
    output = await dump(args)
    args.out.write_text(
        json.dumps(output, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    sys.stdout.write(f"Read-only dump written to {args.out}\n")
    sys.stdout.write(
        "Review the file, then share it (not the token and not your password).\n"
    )
    return 0


def main() -> int:
    """Run the read-only dump from the command line."""

    return asyncio.run(async_main())


if __name__ == "__main__":
    raise SystemExit(main())
