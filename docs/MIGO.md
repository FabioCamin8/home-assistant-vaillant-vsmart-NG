# Reported fields and MiGo support

vSMART and MiGo accounts use the same Netatmo cloud, the same setup flow and the same
`ThermostatClient`. This document describes which entities the integration derives from
the fields the API reports, and what is specific to MiGo.

## Ecosystem profile

The integration passes `profile_for_client_id(client_id)` to the library. A client ID that
contains `sdbg` (the MiGo user prefix) selects the MiGo profile, which changes the
`app_identifier` of the `homesdata` request. Everything else, including every command, is
the same for both.

## Requests

A refresh needs no extra request for these entities. They use the responses that every
refresh (about five minutes) already reads: `homesdata`, `getthermostatsdata` and, once per
home, `homestatus`. Only a changed setting is read back separately, see [Settings](#settings).

The library also offers `getreadonlydevicestate`, the detailed `homesdata` and
`getconfigs`. The integration does not call them, because no entity uses them yet. On the
installations tested so far, `getreadonlydevicestate` returned no field that the other
responses lack.

## When an entity exists and when it is available

Each entity is created only once its own field has been reported with a valid value. `0`,
`false` and an empty error list are valid values.

| Situation | Result |
| --- | --- |
| The field has never been reported | No entity. The field is checked at every refresh, so the entity appears later without a reload. |
| `homestatus` could not be read at this refresh | The entity is unavailable and recovers with the next successful read. |
| The field is missing or invalid in a successful response, after it was reported | The state is unknown. |

After a restart of Home Assistant the entities stay registered, and are unavailable until
their field is reported again.

## Entities

| Entity | Source | Notes |
| --- | --- | --- |
| Water pressure | module `water_pressure` | bar |
| WiFi / RF signal | module `wifi_strength` / `rf_strength` | Raw value without a unit, because the unit is not verified. Disabled by default. |
| Gateway / thermostat firmware | module `firmware_revision`, else `getthermostatsdata` | Disabled by default |
| Battery state | module `battery_state` | The battery percentage sensor is unchanged. |
| Heating power request | room `heating_power_request` | 0–100 %. Not seen yet on the installations tested. |
| Room humidity | room `humidity` | Not seen yet on the installations tested. |
| Room temperature | Same value as the climate entity | `homestatus`, else `getthermostatsdata` |
| Boiler status | Same value as the climate entity | `homestatus`, else `getthermostatsdata` |
| Boiler error, maintenance, low water pressure, internal error | module `boiler_error` | The raw codes are in the `errors` attribute. |
| eBus error | module `ebus_error` | |
| Gateway reachable | module `reachable` | `homestatus`, else `homesdata`. The tested MiGo account reports it only in `homesdata`. |
| Thermostat reachable | module `reachable`, else the room's | |

Room values of a room that `homestatus` reports as unreachable are not used. A module or
room for which `homestatus` returns conflicting records counts as not readable.

### MiGo only

These are derived from the home mode and the schedules in `homesdata`, and have only been
checked on MiGo. They are not created for vSMART accounts.

| Entity | Source | Notes |
| --- | --- | --- |
| Boiler mode | home `therm_mode` and the room modes of `homestatus` | `normal`, `dhw_only`, `frost_guard`; unknown if no room reports its mode, unless the home is in frost guard |
| Away | home `therm_mode` | |
| Scheduled hot water | active event schedule and home `therm_mode` | Whether the current slot enables hot water; off during Away; unknown if the slot is on and the home mode is missing |

## Settings

| Entity | Source | Command | Device |
| --- | --- | --- | --- |
| Heating anticipation (switch) | home `anticipation` | `api/sethomedata`, with the home ID and `anticipation` only | The home's gateway |
| Temperature offset (number, °C) | room `measure_offset_NAVaillant_temperature` | `api/setroommeasureoffset`, with the home and room IDs | The room's thermostat |

Both values come from the regular `homesdata` response. There is one switch for each home
and one number for each room, also when a home has several gateways or a room several
thermostats. The rules above apply: `false` and `0` are valid, an entity is created once
its field has been reported, and a field that goes missing later makes the state unknown.
If `homesdata` no longer lists the home or room, the entity is unavailable.

A change works like this:

1. The command is sent once. An application error on HTTP 200 counts as a failure.
2. `homesdata` is read at once, and up to three more times after 3, 7 and 10 seconds,
   until it reports the new value. The command is not sent again.
3. The entity shows only values that `homesdata` reported. If the new one is still missing
   after the last read, the action ends with an error that says so. The next regular
   refresh shows the actual value.

Changes run one at a time. These reads update only the two settings, so a room temperature
corrected by a new offset follows with a regular refresh.

The number accepts −5 to 5 °C in steps of 0.1 °C. This range is provisional: the limits in
the official apps have not been confirmed. The offset is a temperature difference, so it is
always in °C, also when Home Assistant uses °F.

## Not implemented

Other heating and hot water settings, quick actions and schedule changes.
