# MiGo (Vaillant Group) 2.4.5.0 — feature and API extraction

This document records what was extracted from the MiGo Android XAPK and from
the Vaillant settings web application that the app opens in a WebView. It also
documents the MiGo-specific additions in this fork of
[home-assistant-vaillant-vsmart-NG](https://github.com/LEOSCHUMY/home-assistant-vaillant-vsmart-NG).

## Method

- Input: `MiGo.+Your+Heating+Assistant_2.4.5.0_APKPure.xapk`
  (`com.vaillantgroup.migo.thermostat`, versionCode `4204500`, target SDK 36).
- Split APKs: base APK plus `config.arm64_v8a` and `config.hdpi`.
- Decompilation: JADX 1.5.1 on the base APK (10,499 classes, two dex files).
- Strings/resources: JADX resource export and `res/values/strings.xml`.
- Web settings app: JavaScript chunks served by
  `https://settings.migo-thermostat.com/` and the Italian/English translation
  files under `/langs/`.
- Reference implementations: `ha-migo-netatmo` (MiGo/Saunier Duval) and
  `home-assistant-vaillant-vsmart-NG` (vSMART).

The native MiGo app uses the Netatmo Energy API. Vaillant's boiler settings
(the heating curve, heating type, hysteresis/PID selection, DHW storage,
etc.) are **not** rendered by native Android code. The app opens a WebView:

```text
https://settings.migo-thermostat.com/#/home/<homeId>?client_id=<app-client-id>
```

That web application is the authoritative source for the settings field names
and request shapes below.

## API architecture

| Base | Purpose |
| --- | --- |
| `https://app.netatmo.net/api/` | Classic Netatmo Energy API endpoints |
| `https://app.netatmo.net/syncapi/v1/` | Newer synchronised API |
| `wss://app.netatmo.net/ws/` | WebSocket channel |
| `https://app.netatmo.net/oauth2/token` | Password/refresh-token OAuth (used by the library) |

Application identifiers found in the APK: `app_thermostat_sdbg`,
`app_thermostat_vaillant`. The settings web bundle also references the
`app_thermostat_migo` deployment name and a translation alias for
`app_thermostat_vaillant`. The upstream library hard-codes
`app_thermostat_vaillant`; this fork preserves that to avoid changing working
authentication.

## Native endpoint inventory

The native app's endpoint builder produces the following paths. Paths under
`/syncapi/v1/` and `/api/` are shown as the app constructs them.

| Path | Area | Notes |
| --- | --- | --- |
| `api/homesdata` | Homes | Home, room, module and schedule topology |
| `syncapi/v1/homestatus` | Status | Current room temperatures/setpoints and boiler status |
| `syncapi/v1/getreadonlydevicestate` | Status | Module settings/status merged by the settings web app |
| `syncapi/v1/getconfigs` | Settings | Per-module settings (the settings web app's primary source) |
| `syncapi/v1/setconfigs` | Settings | DHW setpoint, DHW always-on, room offsets |
| `syncapi/v1/setstate` | Control | Room/module state |
| `api/sethomedata` | Control | Home modes, anticipation, default duration, DHW control |
| `api/setthermmode` | Control | Legacy home mode |
| `api/getmeasure` | History | Device/module measures (energy, boiler runtime, …) |
| `api/getroommeasure` | History | Room-level measures |
| `api/createnewhomeschedule` | Schedules | Create |
| `api/renamehomeschedule` | Schedules | Rename |
| `api/synchomeschedule` | Schedules | Modify |
| `api/switchhomeschedule` | Schedules | Select active schedule |
| `api/deletehomeschedule` | Schedules | Delete |
| `api/getuser` | Account | Current user |
| `api/gethomeusers` | Account | Home users |
| `api/updatehome`, `api/updatedevice`, `api/updatemodule`, `api/updateroom` | Management | Rename/edit |
| `api/addroomtohome`, `api/removeroomfromhome` | Management | Rooms |
| `api/assigndevicetohome`, `api/assigndevicetoroom` | Management | Device placement |
| `api/removedevicefromhome`, `api/removedevicefromroom` | Management | Device removal |
| `api/removeuseraccesstohome` | Account | Sharing |
| `api/setdevicestatus`, `api/setuserdata` | Management | Device/account settings |
| `api/StartPairing` | Installation | Pairing |
| `syncapi/v1/ackLocalResources` / similar local-resource actions | App | Bookkeeping |

The native app also uses `oauth2/token`, `oauth2/revoke`, and the WebSocket
endpoint for push updates.

The upstream vSMART library (kept for compatibility in this fork) additionally
uses:

| Path | Purpose |
| --- | --- |
| `api/getthermostatsdata` | Legacy vSMART device/module data |
| `api/setsystemmode` | vSMART system mode |
| `api/setminormode` | vSMART minor mode |
| `api/syncschedule` | vSMART schedule |
| `api/switchschedule` | vSMART schedule selection |
| `api/sethotwatertemperature` | vSMART DHW setpoint |
| `api/modifydeviceparam` | vSMART default setpoint duration |

These paths were not found in the MiGo native endpoint builder; they remain
for vSMART accounts.

## Settings web app endpoint inventory

The bundle exposes these HTTP methods (the HTTP service lower-cases endpoint
names). Reads on the sync service were issued as GET by the browser app; the
same endpoints accept POST JSON, which is what this fork uses.

| Endpoint | Request body (where known) | Purpose |
| --- | --- | --- |
| `api/changeheatingcurve` | `{"device_id": "...", "slope": 26}` or `{"device_id": "...", "reset": true}` | Set or reset the heating curve |
| `api/setheatingsystem` | `{"device_id": "...", "heating_type": "radiator"}` | Heating type |
| `api/changeheatingalgo` | `{"device_id": "...", "algo_type": "simple_algo"\|"pid_algo", "algo_params": {"high_deadband": 3}}` | Algorithm/hysteresis |
| `api/changepidperiod` | `{"device_id": "...", "period": 50}` | PID minimum heating time |
| `api/changecontactservice` | `{"device_id": "...", "reset": true}` or contact fields | Installer/contact service |
| `api/changedevicebehavior` | device-behaviour payload | Device behaviour |
| `api/setroommeasureoffset` | `[{"room_id": "...", "home_id": "...", "data_type": "temperature", "device_type": "NAVaillant", "offset": -1.5}]` | Per-room measured-temperature offset |
| `api/truetemperature` | room temperature payload | Corrected room temperature |
| `api/thermoregulation/v1/heatingsystem` | heating-controller payload | Heating-controller configuration |
| `api/thermoregulation/v1/rhc` | RHC configuration | Heating-controller (RHC) configuration |
| `api/thermoregulation/v1/minHeatingTime` | query `device_id` | Read min on/off time |
| `api/thermoregulation/v1/setMinHeatingTime` | `min_heating_on_time`, `min_heating_off_time` | Set min on/off time |
| `syncapi/v1/getconfigs` | `{"home_id": "..."}` | Read per-module and home settings |
| `syncapi/v1/getreadonlydevicestate` | `{}` | Read module status/settings |
| `syncapi/v1/setconfigs` | `{"home_id": "...", "home": {"modules": [...]}}` | Write module settings |
| `api/sethomedata` | `{"home": {"id": "...", ...}}` | Home-level settings |
| `api/gethomeusers` | `{"home_id": "..."}` | Home users |
| `api/generatehomeadminaccesscode` | `{"home_id": "..."}` | Admin access code |
| `api/getmeasurecsv`, `api/getroommeasurecsv` | measure query | CSV export |
| `api/removedata`, `api/removeroomdata`, `api/transfermeasurements` | data-management payload | Data management |
| `api/simplifiedfuturemeasure` | forecast query | Future-measure/forecast |
| `api/gethomecomparisoncharts` | comparison query | Comparison charts |
| `syncapi/v1/ackLocalResources` | local resource acknowledgement | App/WebView bookkeeping |
| `api/homesdata`, `api/homestatus`, `api/setstate`, `api/setthermmode`, schedules | as above | General Netatmo Energy API |

## Settings and values extracted

### Field sources

The settings web app merges two module sources
(`getconfigs` and `getreadonlydevicestate`) and reads home-level values from
`homesdata`.

| Setting | API field | Source | UI range / mapping | Write endpoint |
| --- | --- | --- | --- | --- |
| Heating curve | `heating_curve_slope` (API int) | Module (`getconfigs` / readonly state) | UI 0.0–5.0, step 0.1, API = ×10; default 2.6 (`heatingCurveDefault: 26`) | `api/changeheatingcurve` |
| Heating type | `therm_heating_type` | Home (`homesdata`); module fallback | `radiator`, `subfloor`, `unknown` | `api/setheatingsystem` |
| Heating algorithm | `therm_heating_algorithm` | Module | `simple_algo`, `pid_algo` | `api/changeheatingalgo` |
| Hysteresis | `simple_heating_algo_deadband` | Module | UI 0.1–2.0 °C, step 0.1, API `high_deadband = UI×10−1`; default 0.1 | `api/changeheatingalgo` (`simple_algo`) |
| PID minimum heating time | `pid_algo_period` | Module | UI 2–7 min; API codes `10,18,24,32,40,50` | `api/changepidperiod` |
| Anticipation | `anticipation` | Home (`homesdata`) | Boolean | `api/sethomedata` |
| DHW setpoint | `dhw_setpoint_temperature` | Module (`getconfigs`) | Min/max from `dhw_temperature_min`/`dhw_temperature_max` | `syncapi/v1/setconfigs` |
| DHW always on | `dhw_always_on` | Module (`getconfigs`) | Boolean | `syncapi/v1/setconfigs` |
| DHW storage | `dhw_control` | Module/home status | `water_tank`, `instantaneous` | `api/sethomedata` |
| Default manual-setpoint duration | `therm_setpoint_default_duration` | Home (`homesdata`) | App form 5–720 min, step 5 | `api/sethomedata` |
| Room temperature offset | `measure_offset_NAVaillant_temperature` | Room (`getconfigs`) | −5.0…+5.0 °C, step 0.1 | `api/setroommeasureoffset` |
| Reset heating curve | — | — |  `reset: true` | `api/changeheatingcurve` |

### Home-status fields relevant to Home Assistant

`homestatus` rooms expose:

- `therm_measured_temperature`
- `therm_setpoint_temperature`
- `therm_setpoint_mode`
- `therm_setpoint_end_time`
- `reachable`
- `heating_power_request` — current requested heating power, 0–100 %

`heating_power_request` is exposed by `homestatus` as a **current** value
(0–100 %). A reliable historical series format was not established in this
work. This fork exposes the current value as a percentage sensor per
thermostat, so Home Assistant's recorder can build the history.

## “Curva di potenza” versus “Curva di riscaldamento”

The MiGo settings WebView (Italian) labels the boiler setting **“Curva di
riscaldamento”**. This is the `heating_curve_slope` value described above: a
slope coefficient, not a live power output. The same web app's localisation
also contains “Heating Power Request” for `heating_power_request`, which is
the live percentage request.

Both are now exposed by this fork:

- **Heating curve** number entity (configuration/read + write).
- **Heating power request** sensor (live 0–100 %).

If the user's “curva di potenza” refers to the instantaneous demand graph, the
new sensor plus HA history is the equivalent. If it refers to the configured
curve, the number entity is the equivalent.

## Other app features observed

The native app also contains:

- Dashboard thermostat controls: target temperature, modes, schedule, boost,
  away, hot-water-only / DHW quick actions, HG/frost protection.
- Multiple homes and rooms, room/module hierarchy, room assignment.
- Weekly schedules: create, modify, select, delete and rename.
- Measurements: boiler on/off time, gas/electric heating and hot-water
  energy, room temperature/setpoint history, `heating_power_request`.
- Alarms/diagnostics: boiler error, eBus error, low water pressure,
  maintenance reminders, gateway/module unreachable, low/empty batteries.
- Account/installation: users, sharing, admin access codes, pairing,
  device/module firmware, WiFi/RF status.
- Data management: CSV export of measurements, forecast/measure queries,
  removal/transfer of measurements.

Not all of these are exposed by the current upstream integration. This fork
adds the Vaillant settings that were missing and the live power-request
sensor; schedules, room management and data export remain read-only or
outside the scope of this change.

## Fork additions

New/changed files:

| File | Change |
| --- | --- |
| `migo_features.py` | Pure conversions, field readers and room-value mapping |
| `migo_client.py` | `MigoThermostatClient` with settings and raw-status methods |
| `entity.py` | Fetches and merges `getconfigs` + `getreadonlydevicestate`; stores home/room settings; adds the settings entity base class |
| `number.py` | Heating curve, hysteresis, PID period, DHW setpoint, room temperature offset |
| `select.py` | Heating type, heating algorithm, DHW storage mode |
| `switch.py` | Anticipation, DHW always on |
| `button.py` | Reset heating curve |
| `sensor.py` | Live heating power request |
| `const.py` | Registers the button platform |
| `translations/en.json`, `translations/it.json` | New entity names/states |
| `tests/test_migo_features.py`, `tests/test_migo_client.py`, `tests/test_migo_entities.py` | Regression tests for conversions, request shapes, settings merge and entity/platform registration |

### Read flow

1. `api/homesdata` is fetched by `MigoThermostatClient.async_get_homes_data_with_raw`,
   yielding both the upstream `Home` objects and the raw home settings
   (`anticipation`, `therm_heating_type`, `therm_setpoint_default_duration`).
2. `api/getthermostatsdata` remains the legacy device/thermostat source.
3. `syncapi/v1/homestatus` is fetched once per home. The library's validated
   snapshot is reused, and `heating_power_request` is read from the same
   response.
4. `syncapi/v1/getconfigs` is fetched once per home; module settings and room
   settings are retained.
5. `syncapi/v1/getreadonlydevicestate` is fetched once; its module records are
   merged over the `getconfigs` records, matching the web app's reducer.

All MiGo settings calls are optional. A failure is logged at debug level and
does not affect legacy thermostat control, room temperatures or boiler status.

### Write flow

Every write uses the payload shapes captured from the app/web app. The client
raises `NonOkResponseException` if a 200 response contains an `errors` list;
the entities translate failures into `HomeAssistantError` and refresh the
coordinator after success.

## Verification

Ran in this workspace:

- `python -m py_compile` over the integration.
- `ruff check custom_components/vaillant_vsmart_ng` — all checks passed.
- `pytest` under Home Assistant 2025.12.5 (Python 3.13) for the new tests and
  the maintainable existing tests — 133 passed. The new files alone are 24
  tests; the additional entity/platform tests exercise Home Assistant
  `CoordinatorEntity` and platform registration without a real cloud account.
- Four legacy test modules (`test_api.py`, `test_config_flow.py`,
  `test_init.py`, `test_switch.py`) import
  `pytest_homeassistant_custom_component` and/or reference APIs that no longer
  exist in this checkout; they were not changed by this fork.

Not verified:

- No live MiGo account or boiler was available. Authentication, endpoint
  availability and the exact account-specific field names for
  `heating_curve_slope` were not tested against the cloud.
- The `syncapi/v1/getreadonlydevicestate` request is sent as POST JSON. The
  web app uses GET; Netatmo's sync API accepts POST for its other read
  endpoints, but this specific method has not been confirmed live.
- The fork preserves the upstream `app_thermostat_vaillant` identifier. A
  brand-specific identifier may be required for some MiGo/Saunier Duval
  accounts.
- A full config-entry setup was not run against a running Home Assistant
  instance; the entity tests construct the coordinator and platforms
  directly with a real Home Assistant test instance.

If the cloud does not return `heating_curve_slope` for an account, the
heating-curve entity mirrors the settings web app: it shows the app's
default 2.6 when settings were loaded but the field is absent, and writes
still go to `/api/changeheatingcurve`. Its `reported_by_api` attribute is
`false` in that case, so a dashboard can distinguish the real cloud value
from the fallback. A live capture of `getconfigs` and
`getreadonlydevicestate` (with IDs/credentials redacted) is the next step to
confirm the field for that account.
