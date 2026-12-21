# Read-only MiGo verification

To verify additional MiGo features without giving anyone write access to the
real heating system, use one of the options below. The first one is the
recommended one.

## Option A — run the read-only dump locally (recommended)

`scripts/migo_readonly_dump.py` obtains a password-grant token, requests only
the `read_thermostat` scope, calls only read endpoints and writes a JSON file
with identifiers, names, emails, locations and secrets replaced by stable
anonymous tokens. It does not store the token or credentials.

A template is provided at `migo-creds.txt` in the repository root. Fill it in
(the file is ignored by git and is created with mode `600`), then run:

```bash
python scripts/migo_readonly_dump.py \
  --creds migo-creds.txt \
  --out migo-readonly-dump.json
```

The script also auto-loads `migo-creds.txt` from the current directory when
`--creds` is omitted. Explicit command-line options override file values.

Alternatively use environment variables:

```bash
export MIGO_CLIENT_ID='...'
export MIGO_CLIENT_SECRET='...'
export MIGO_USERNAME='...'
export MIGO_PASSWORD='...'
export MIGO_USER_PREFIX='sdbg'
export MIGO_APP_VERSION='2.4.5.0'
python scripts/migo_readonly_dump.py --out migo-readonly-dump.json
```

The script reads:

- `api/homesdata`
- `syncapi/v1/getconfigs`
- `syncapi/v1/getreadonlydevicestate`
- `syncapi/v1/homestatus`
- `api/gethomeusers`
- `api/getmeasure` (energy/boiler-runtime types, last day by default)
- `api/homesdata` with `home_id` and `detailed_config=true`, the settings
  WebView's detailed module/home read
- read-only probes for `getconfigs` filters (`device_types`/`module_ids` as
  list and JSON-string forms), `getreadonlydevicestate` with
  `station_id`/`home_id` and both sync/api paths, and the legacy
  `getthermostatsdata` endpoint

It never calls a write endpoint. The generated file can be reviewed before it
is shared. Even the token is excluded from the file; only its reported scope
and expiry metadata are included.

This dump is enough to verify:

- whether an account returns `heating_curve_slope`,
  `simple_heating_algo_deadband`, `pid_algo_period`, `therm_heating_algorithm`,
  `therm_heating_type`, `dhw_always_on`, `dhw_control`, `therm_mode`,
  `temperature_control_mode` and the other fields used by this fork;
- which diagnostic fields (`boiler_error`, `ebus_error`, `water_pressure`,
  `wifi_strength`, `rf_strength`, `firmware_revision`, `behavior`, humidity,
  reachability) the account/device actually exposes;
- the schedule/timetable/event-schedule structure (`schedules`,
  `linked_schedules`, zones, `dhw_enabled`);
- the capability names and linked-schedule label names (redacted IDs keep
  their relationships);
- the module/room topology and measurement response shapes;
- the fields available in `gethomeusers` (roles, but not the actual emails).

## First real-account result (redacted)

The first dump from a MiGo/Saunier Duval account (`NAEbusSdbg`, one
`NAVaillant` gateway and one `NAThermVaillant` thermostat) confirmed:

- `getconfigs` returned only DHW settings for the gateway
  (`dhw_setpoint_temperature`, `dhw_temperature_min/max`,
  `dhw_always_on`, `rf_stats`);
- `getreadonlydevicestate` returned `modules: []` with no errors;
- `homesdata` contained the home, room, schedules, anticipation, therm mode,
  temperature control mode, default duration and module topology, but **no**
  `heating_curve_slope`, `therm_heating_algorithm`,
  `simple_heating_algo_deadband`, `pid_algo_period` or
  `therm_heating_type`;
- `homestatus` contained the expected live status (boiler/eBus errors,
  DHW enabled, pressure, WiFi/RF, firmware, room temperature/setpoint);
- `getmeasure` returned the requested energy/boiler-runtime series.

The first dump did not request `detailed_config`, so the heating settings
appeared absent and the fork's heating-curve entity showed the WebView's
default 2.6 with `reported_by_api=false`. The next read-only dump added the
parameter/path probes above and recorded the granted token scope. The fields
were later found through the detailed homesdata request described below.

## Second dump (read_thermostat and all_scopes)

The follow-up dumps confirmed that the two scopes return the same data for
this account:

- neither contains `heating_curve_slope`, `therm_heating_algorithm`,
  `simple_heating_algo_deadband`, `pid_algo_period` or `therm_heating_type`;
- the `getconfigs` `device_types`/`module_ids` probes still return only the
  gateway DHW fields;
- the comprehensive `getreadonlydevicestate` probe with both `station_id`
  and `home_id` still returns `modules: []`;
- the legacy and app-host `getthermostatsdata` responses expose a
  `house_models` object for the gateway.

The `house_models` object is useful but is not the manual configuration:

- `house_models.<gateway>.pid_algo.period` was `18` (3 minutes with the
  app's PID code table);
- `house_models.<gateway>.hc_gefs.slope` was `8` (0.8 in the app's ×10
  convention);
- `house_models.<gateway>.gefs` contains the learned GEFS parameters;
- `simple_algo` was absent.

The manual value was absent from those responses because the settings
WebView uses a different `homesdata` request, not because it was write-only.
See the next section.

## Detailed configuration found

The settings WebView's settings read is:

```text
GET /api/homesdata?home_id=<home_id>&detailed_config=true
```

That response returns the manual heating settings:

- `homes[].therm_heating_type` (home level);
- `modules[].heating_curve_slope`;
- `modules[].therm_heating_algorithm`;
- `modules[].pid_algo_period`;
- `modules[].simple_heating_algo_deadband` when the simple algorithm is
  active.

On the verified SDBG account, using a `read_thermostat` token:

- `heating_curve_slope = 5` → the app shows 0.5;
- `pid_algo_period = 32` → the app shows 5 minutes;
- `therm_heating_algorithm = pid_algo` → advanced/PID;
- `therm_heating_type = radiator`;
- `simple_heating_algo_deadband` is absent in PID mode;
- `anticipation = false`, matching the app.

The earlier dumps missed these fields because they did not request
`detailed_config=true`. The `getconfigs` and `getreadonlydevicestate`
responses remain sparse. The `house_models` values (`hc_gefs.slope = 8`,
`pid_algo.period = 18`) are learned model values, not the manual settings.
The dump script now includes the per-home detailed call, and the integration
merges that response.

The helper's redactor was extended to remove boiler serials, MAC-keyed
`house_models` keys, room-module MACs, home/place coordinates, altitude and
MongoDB `$oid` values. Raw dumps are ignored by git; review any local capture
before sharing it.

## Option B — give a read-only OAuth token

The Netatmo scope list used by the MiGo app includes:

```text
read_thermostat
write_thermostat
```

The token request can ask for `scope=read_thermostat` only. The script above
does exactly that and warns if the token response reports
`write_thermostat`. A token must be treated as a password-equivalent secret:
store it outside the repository, do not paste it into chat, and delete it
when the verification is finished.

Whether the MiGo OAuth client honours a reduced password-grant scope is
account-dependent and has not been verified here. If the token response does
not report a scope, do not assume that a reduced scope was granted. In that
case use Option A or Option C.

If the OAuth client rejects `read_thermostat`, the local dump can be run with
`--scope all_scopes`; the script still calls only read endpoints and never
writes the token to disk or to the dump. Do not share that token.

Note: **sharing a MiGo home is not a read-only mechanism.** The app's own
string for a home guest is “Permanent and full access to all products in the
home”. A second account invited to the home can still control it. Do not use
home sharing when you need strictly read-only access.

## Option C — enforce read-only at the network layer

If the token may carry write scope, put a local proxy in front of
`https://app.netatmo.net` that allows only read paths:

```text
api/homesdata
api/getmeasure
api/gethomeusers
syncapi/v1/getconfigs
syncapi/v1/getreadonlydevicestate
syncapi/v1/homestatus
```

Block every other method/path (including `sethomedata`, `setstate`,
`setconfigs`, `changeheatingcurve`, `switchhomeschedule`, etc.). Authenticate
with the token/credentials only through that proxy. This gives a hard
network-level guarantee even if the OAuth token itself is broader.

## Verifying writes without giving write access

A strictly read-only dump cannot prove that a command payload is accepted or
that the cloud echoes the new value. The safe workflow is:

1. Run the read-only dump before the change.
2. Change one setting in the MiGo app (or in a test home).
3. Run the read-only dump again.
4. Compare the two JSON files.

This verifies the command's effect through the read paths while the agent
never receives write access. For actual write-payload verification, a
separate test home with explicit write authorization is the right boundary;
do not grant write access to the real installation just for testing.

## What is deliberately not sent

The dump replaces IDs, names, emails, GPS/location fields, serials, MACs and
secrets. It also excludes the access/refresh tokens. The output still contains
non-identifying operational values (for example `heating_curve_slope`,
`boiler_error`, temperatures, schedule timetables) because those are the
values needed to verify the integration.
