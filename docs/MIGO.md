# MiGo support

This document describes how the integration supports MiGo accounts in
addition to Vaillant vSMART accounts: which API calls are made, how the data is
merged, which entities are created and how the values are
converted.

## Account detection

MiGo and vSMART use the same Netatmo cloud and the same setup flow. The
integration selects the MiGo extensions only when the configured OAuth client
id contains `sdbg` (the MiGo user prefix):

| Configured client id | API client | Behaviour |
| --- | --- | --- |
| contains `sdbg` | `MigoThermostatClient` | MiGo settings and diagnostics (read only) |
| anything else | `ThermostatClient` | Unchanged vSMART behaviour |

`MigoThermostatClient` subclasses the library's `ThermostatClient`, so
authentication, token refresh, retries and every existing vSMART call are
inherited unchanged. It sends `app_identifier=app_thermostat_sdbg` with the
`homesdata` request.

All MiGo-only entities are created only when the MiGo settings reads return
data. A vSMART entry, or a MiGo entry whose settings reads fail, keeps the
existing entities. This part only reads data; climate and water heater
behaviour is unchanged.

## Read flow

Every coordinator refresh (about five minutes) performs:

1. `POST api/homesdata` — homes, rooms, modules and schedules. The raw home
   dictionaries are kept because the library's `Home` model drops the
   MiGo-specific fields (`anticipation`, `therm_heating_type`,
   `therm_setpoint_default_duration`, `therm_mode`, `therm_mode_endtime`,
   `schedules`, ...).
2. `POST api/homesdata` with `home_id` and `detailed_config=true`, once per
   home — returns the manual heating settings of the boiler module
   (`heating_curve_slope`, `therm_heating_algorithm`, `pid_algo_period`,
   `simple_heating_algo_deadband`). Its fields are added to the raw home;
   fields the base `homesdata` already has are kept.
3. `api/getthermostatsdata` — unchanged legacy device data.
4. `POST syncapi/v1/homestatus`, once per home — the library's validated
   snapshot is reused; the same response also provides raw room fields
   (humidity, reachability, `heating_power_request`) and raw module fields
   (boiler errors, water pressure, signal strength, firmware).
5. `POST syncapi/v1/getconfigs`, once per home — module and room settings
   (DHW setpoint/limits, DHW always-on, room temperature offsets).
6. `POST syncapi/v1/getreadonlydevicestate` — read-only module state.

Steps 2 and 5 are settings reads. Their results are kept for 30 minutes and
reused by the refreshes in between, so most refreshes of a MiGo home add only
step 6 to the vSMART requests. Only valid responses are kept: an HTTP 200
response that reports an error, is not valid JSON, lacks the expected body,
describes another home, or has `modules`/`rooms` that are not lists counts as
a failed read. A failed read is retried at the next refresh, and the last good result,
if any, is used meanwhile. After HTTP 429 the three optional reads pause for 5
minutes, doubling on each further 429 up to 60 minutes. Step 6 is checked the
same way; an empty module list is a valid result, and only a valid response
resets the 429 backoff to its first step. Steps 1 and 4 already carry the other MiGo fields and need no
extra request.

Module records are merged in this order, later sources winning:
detailed `homesdata` → `getconfigs` → `getreadonlydevicestate` → `homestatus`.
Room records merge the same way. A sparse `getconfigs` response therefore
never removes fields provided by the detailed `homesdata` read.

The two `syncapi/v1` settings reads use POST with a JSON body. If the server
answers HTTP 405, the same read is retried once as an authenticated GET.

Steps 2, 5 and 6 are optional. A failure, including a timeout, is logged at
debug level and does not affect thermostat control, room temperatures, boiler
status or energy sensors. An authentication error is still raised.

## Entities

| Entity | Source field | Notes |
| --- | --- | --- |
| Heating power request | room `heating_power_request` | 0–100 %, per thermostat; HA history provides the curve |
| Room temperature | resolved room temperature | Standalone sensor per thermostat |
| Room humidity | room `humidity` | Only when reported |
| Boiler mode | home `therm_mode` + room modes | `normal`, `away`, `dhw_only`, `frost_guard`, ... |
| Water pressure | module `water_pressure` | bar |
| WiFi / RF signal | `wifi_strength` / `rf_strength` | Diagnostic |
| Gateway / thermostat firmware | `firmware_revision` | Diagnostic |
| Battery state | module `battery_state` | Only when reported |
| Boiler, eBus, maintenance, low water pressure, internal errors | module `boiler_error` / `ebus_error` | Problem binary sensors |
| Boiler status | `homestatus` boiler status | Running binary sensor |
| Gateway / thermostat reachable | `reachable` | Connectivity binary sensors |
| Away | home `therm_mode` | |
| Scheduled hot water | active event schedule timetable | Whether the current timetable zone enables DHW |

## Not implemented

Room, device and user management, installer pairing, data export and the
thermoregulation v1 heating-controller settings are not exposed. They are
either not entity-friendly or risky to write without a confirmed request
shape.
