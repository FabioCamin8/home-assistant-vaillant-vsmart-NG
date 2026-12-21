# MiGo (Vaillant Group) 2.4.5.0 — feature and API extraction

This document records what was extracted from the MiGo Android XAPK and from
the Vaillant settings web application that the app opens in a WebView. It also
documents the MiGo-specific additions in this fork of
[home-assistant-vaillant-vsmart-NG](https://github.com/LEOSCHUMY/home-assistant-vaillant-vsmart-NG).

Fork: [FabioCamin8/home-assistant-vaillant-vsmart-NG](https://github.com/FabioCamin8/home-assistant-vaillant-vsmart-NG)
(release `v0.3.2`).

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
| `api/homesdata` | Homes | Home, room, module and schedule topology; `home_id` + `detailed_config=true` returns the manual heating settings |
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

The settings web app merges the detailed `homesdata` module fields with
`getconfigs` and `getreadonlydevicestate`, and reads home-level values from
the detailed home.

| Setting | API field | Source | UI range / mapping | Write endpoint |
| --- | --- | --- | --- | --- |
| Heating curve | `heating_curve_slope` (API int) | Detailed module (`homesdata` with `detailed_config=true`; getconfigs/readonly if returned) | UI 0.0–5.0, step 0.1, API = ×10; default 2.6 (`heatingCurveDefault: 26`) | `api/changeheatingcurve` |
| Heating type | `therm_heating_type` | Detailed home (`homesdata`); module fallback | `radiator`, `subfloor`, `unknown` | `api/setheatingsystem` |
| Heating algorithm | `therm_heating_algorithm` | Detailed module (`homesdata`) | `simple_algo`, `pid_algo` | `api/changeheatingalgo` |
| Hysteresis | `simple_heating_algo_deadband` | Detailed module (`homesdata`) | UI 0.1–2.0 °C, step 0.1, API `high_deadband = UI×10−1`; default 0.1 | `api/changeheatingalgo` (`simple_algo`) |
| PID minimum heating time | `pid_algo_period` | Detailed module (`homesdata`) | UI 2–7 min; API codes `10,18,24,32,40,50` | `api/changepidperiod` |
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

## Coverage after this fork

The following table is the current app-to-Home-Assistant gap analysis. "Covered"
means there is a native entity in this fork; it does not mean the endpoint was
verified against a live account.

| Area | MiGo app capability | Home Assistant after this fork |
| --- | --- | --- |
| Heating settings | Heating curve, heating type, algorithm, hysteresis, PID period, anticipation, default manual duration, room offset, DHW setpoint/always-on/storage, curve reset | Covered (number/select/switch/button) |
| Quick actions | Normal, Away, DHW only, Frost guard, Boost | Covered (climate presets; Away switch; water-heater operation modes; Boost = 30 °C for 60 min) |
| Away return time | Away until a date/time | Covered (`datetime` entity when the HA version has the platform) |
| Schedule selection | Select the active heating schedule | Covered by the MiGo schedule select (the upstream schedule switches remain) |
| Schedule editing | Create/modify/delete/rename heating and DHW schedules | **Modify** covered by the `sync_schedule` service using the verified `synchomeschedule` payload. Create/delete/rename endpoints remain unimplemented; current scheduled DHW state is exposed as a binary sensor |
| Diagnostics | Boiler error, eBus error, maintenance, low water pressure, internal error, boiler status, gateway/thermostat reachability, boiler quick-action mode | Covered (binary sensors/sensor) |
| Room/diagnostic values | Room temperature, room humidity, outdoor temperature, water pressure, battery percent/state, WiFi/RF signal, firmware | Covered (sensors) |
| Measurements | Gas/electric heating and hot-water energy, boiler runtime, heating power request | Covered (existing sensors + live `heating_power_request` sensor) |
| Device behaviour | Relay polarity (normal/inverted) | Covered when the module reports the `behavior` bit |
| Home/room/device management | Add/remove/rename rooms, rename home/device, assign modules to rooms | **Not implemented** |
| Account/users | Users, sharing, admin access code | **Not implemented** |
| Installer/installation | Pairing, Wi-Fi setup, installer contact service | **Not implemented** (not entity-friendly; pairing is BLE/Wi-Fi workflow) |
| Thermoregulation v1 | Heating-controller/RHC configuration, min on/off time | **Not implemented**; device-dependent and not captured live |
| Data management | CSV export, remove/transfer measurements, forecast/comparison charts | **Not implemented** |
| Home profile/energy advice | Questionnaire/home profile used for advice | **Not implemented** |

The remaining rows are not blockages for the heating-curve fix. They are
management, account, installer, or schedule-editor capabilities. Schedule
modification uses the verified iOS schedule payload; schedule
creation/deletion/rename and room/user management remain out until their
payloads are captured because a wrong payload can corrupt schedules or device
placement.

## Schedule save service

`vaillant_vsmart_ng.sync_schedule` saves an existing heating or DHW schedule
with the payload verified from the iOS app cache:

```yaml
service: vaillant_vsmart_ng.sync_schedule
data:
  schedule_id: "<existing schedule id>"
  schedule:
    name: "New name"
    away_temp: 18
    zones:
      - id: "<zone id>"
        name: "Night"
        type: 1
        rooms:
          - id: "<room id>"
            therm_setpoint_temperature: 17
    timetable:
      - zone_id: "<zone id>"
        m_offset: 0
```

The service also accepts the `homesdata` read shape with
`zones[].rooms_temp[]` using `room_id`/`temp`; it converts that to the write
shape automatically. If `schedule` is omitted the current schedule is resent.
`schedule_name` can be used instead of `schedule_id`; `home_id` disambiguates
multiple homes. The service fills `schedule_id`, `home_id` and the native
`app_identifier` (for an SDBG client, `app_thermostat_sdbg`). It refreshes the
coordinator after the write.

This covers modification of an existing schedule. The create, delete and
dedicated rename endpoints are still not implemented; the save payload
includes the name, but the app's separate rename endpoint was not captured.

## Fork additions

New/changed files:

| File | Change |
| --- | --- |
| `migo_features.py` | Pure conversions, field readers and room-value mapping |
| `migo_schedule.py` | Event/DHW timetable helpers and the verified `synchomeschedule` payload builder |
| `migo_client.py` | `MigoThermostatClient` with settings, quick-action, schedule-save, schedule-switch and raw-status methods |
| `entity.py` | Merges homesdata/getconfigs/readonly-state/homestatus module and room records; stores room modes, humidities and boiler quick-action modes |
| `number.py` | Heating curve, hysteresis, PID period, DHW setpoint, room temperature offset |
| `select.py` | Heating type, heating algorithm, DHW storage mode, active heating schedule, relay polarity |
| `switch.py` | Anticipation, DHW always on, Away |
| `button.py` | Reset heating curve |
| `sensor.py` | Heating power request, room temperature/humidity, boiler mode, water pressure, WiFi/RF, firmware, battery state |
| `binary_sensor.py` | Boiler/eBus/maintenance/water-pressure/internal errors, boiler status, reachability, Away, scheduled DHW |
| `datetime.py` | Away return time (loaded only when the HA version has the datetime platform) |
| `climate.py` | MiGo quick-action presets, HVAC OFF, boost, Away, DHW-only and frost-guard writes |
| `water_heater.py` | MiGo DHW setpoint read/write and quick-action operation modes; legacy vSMART paths retained |
| `services.py` | `sync_schedule` service handler and schedule lookup |
| `services.yaml` | Service fields/descriptions for the Home Assistant UI |
| `const.py` | Registers binary_sensor, button and conditional datetime platforms |
| `translations/en.json`, `translations/it.json` | New entity names/states and service descriptions |
| `scripts/migo_readonly_dump.py` | Redacted read-only account dump helper |
| `tests/test_migo_features.py`, `tests/test_migo_client.py`, `tests/test_migo_entities.py`, `tests/test_migo_schedule.py`, `tests/test_migo_services.py`, `tests/test_readonly_dump.py` | Regression tests for conversions, request shapes, settings/status merges, quick-action and schedule writes, schedule resolution, service lookup, entity/platform registration and the read-only dump |

### Read flow

1. `api/homesdata` is fetched by `MigoThermostatClient.async_get_homes_data_with_raw`,
   yielding both the upstream `Home` objects and the raw home settings
   (`anticipation`, `therm_heating_type`, `therm_setpoint_default_duration`,
   `therm_mode`, schedules, modules and rooms).
2. `api/getthermostatsdata` remains the legacy device/thermostat source.
3. `syncapi/v1/homestatus` is fetched once per home. The library's validated
   snapshot is reused, and the same response supplies raw room fields
   (humidity, reachability), raw module fields (boiler/eBus errors, pressure,
   signals) and `heating_power_request`.
4. `syncapi/v1/getconfigs` is fetched once per home; module settings and room
   settings are retained.
5. `syncapi/v1/getreadonlydevicestate` is fetched once; its module records are
   merged over the `getconfigs` records, matching the web app's reducer.

Merge order for module settings is homesdata (static) → getconfigs →
getreadonlydevicestate → homestatus (live). Room records merge the same way.
This is the order the MiGo settings web app uses, with live status taking
precedence over stale configuration.

Both sync reads use POST JSON first and fall back to a Bearer-authenticated GET
if the endpoint answers 405, covering the web app's GET usage without giving up
the native app's POST behaviour.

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
  the maintainable existing tests — 172 passed. The new files alone are 63
  tests; the additional entity/platform tests exercise Home Assistant
  `CoordinatorEntity` and platform registration without a real cloud account.
- Four legacy test modules (`test_api.py`, `test_config_flow.py`,
  `test_init.py`, `test_switch.py`) import
  `pytest_homeassistant_custom_component` and/or reference APIs that no longer
  exist in this checkout; they were not changed by this fork.

Not verified:

- A live MiGo account was read through the redacted dump; no write action was
  performed against the boiler during verification.
- The `syncapi/v1/getreadonlydevicestate` and `getconfigs` reads try POST JSON
  first and fall back to GET only on HTTP 405. Read-only POST and GET probes
  were exercised; write paths remain unverified.
- MiGo quick-action writes (`sethomedata` therm_mode/temperature_control_mode
  and `setstate` room modes) use the shapes documented by the settings web
  app and the `ha-migo-netatmo` reference, but were not exercised against a
  live boiler from this workspace.
- The active-schedule select uses `api/switchhomeschedule`. Schedule
  modification now uses the verified `synchomeschedule` payload from the iOS
  app cache; the separate create/delete/rename payloads were not captured and
  remain unimplemented.
- The diagnostic sensor fields (`boiler_error`, `ebus_error`,
  `water_pressure`, `wifi_strength`, `rf_strength`, `firmware_revision`,
  `behavior`) depend on the account/device exposing them in homesdata,
  getconfigs, readonly state or homestatus.
- The `datetime` platform is loaded only when the installed Home Assistant
  exposes `homeassistant.components.datetime`; older versions keep all other
  entities but do not get the Away-until entity.
- The fork preserves the upstream `app_thermostat_vaillant` identifier. A
  brand-specific identifier may be required for some MiGo/Saunier Duval
  accounts.
- A full config-entry setup was not run against a running Home Assistant
  instance; the entity tests construct the coordinator and platforms
  directly with a real Home Assistant test instance.

The real read-only dumps (redacted, SDBG/NAEbusSdbg) initially showed only
DHW fields in `getconfigs`, `modules: []` in `getreadonlydevicestate`, and no
heating settings. The missing request was the settings WebView's per-home
detailed read:

```text
GET /api/homesdata?home_id=<home_id>&detailed_config=true
```

That response supplies the manual values. On the verified account:

- `modules[0].heating_curve_slope = 5` → app shows 0.5;
- `modules[0].therm_heating_algorithm = pid_algo` → advanced/PID;
- `modules[0].pid_algo_period = 32` → app shows 5 minutes;
- `homes[0].therm_heating_type = radiator`;
- `simple_heating_algo_deadband` is absent in PID mode.

The fork now requests this detailed config per home and merges it into the
static module/home settings. The sparse `getconfigs` response must be merged
into those detailed module fields, not replace them. The
`getthermostatsdata.house_models` values (0.8 slope, 3-minute PID period) are
learned model values, not the manual settings.

`getthermostatsdata` is still useful as a supplementary read, but the manual
heating curve, algorithm, PID period and heating type come from the detailed
homesdata response. If an account does not expose `heating_curve_slope` even
there, the heating-curve entity still falls back to the app default 2.6 with
`reported_by_api=false`. The verified account returns 5.

The redacted read-only workflow is implemented in
`scripts/migo_readonly_dump.py` and documented in
[MIGO_READONLY_VERIFICATION.md](MIGO_READONLY_VERIFICATION.md). It requests
only `read_thermostat`, never calls a write endpoint and excludes the token
from the generated file.
