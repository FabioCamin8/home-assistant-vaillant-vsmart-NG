# MiGo iOS 2.4.2 app-data cache analysis

A WQ Files backup of the iPhone app data container for
`com.vaillantgroup.migo.thermostat` was inspected locally on 2026-12-21.

- App version: `2.4.2` (build `67`)
- Running OS in the captured requests: iOS `27.3.0`
- Native networking: Alamofire 5.8.0
- Native app identifier on this account: `app_thermostat_sdbg`
- Native app type: `app_thermostat_sdbg`
- The native iOS requests use POST JSON, not the WebView's GET requests.

> Implementation status (v0.3.2): the verified schedule-save payload is
> exposed through `vaillant_vsmart_ng.sync_schedule`; the native app id is
> derived from the OAuth client id and included in `setstate` and schedule
> writes. Create/delete/rename schedule payloads are still needed.

The backup contains the app's native URL cache
(`Library/Caches/com.vaillantgroup.migo.thermostat/Cache.db`) with eight
recent responses. It also contains preferences, WebKit statistics and
third-party SDK caches. The raw backup is sensitive: the cached
`NSURLRequest` objects contain the `Authorization` header. Do not share a
raw WQ backup publicly.

## Cached native API calls

| Endpoint | Purpose |
| --- | --- |
| `POST /syncapi/v1/homestatus` | Live room/module status |
| `POST /api/homesdata` | Base home, room, module and schedule data |
| `POST /syncapi/v1/getconfigs` | Sparse getconfigs response |
| `POST /api/gethomemeasure` | Home-level measures (for example `sum_boiler_on`) |
| `POST /api/synchomeschedule` | Save an edited heating schedule |
| `POST /syncapi/v1/setstate` | Set a room setpoint mode |
| `POST /api/addpushcontext` | Register Apple push credentials |
| `wss /ws/` | WebSocket connection |

The native `homesdata` and `getconfigs` responses are still sparse for the
heating settings. They do not contain `heating_curve_slope`,
`therm_heating_algorithm`, `pid_algo_period` or `therm_heating_type`.
The settings WebView's per-home `homesdata` request with
`home_id` + `detailed_config=true` remains the source for those fields.

## Verified schedule save payload

`/api/synchomeschedule` is a real write that the iOS app made successfully
(response `{"status":"ok","body":[]}`). Its shape is:

```json
{
  "default": false,
  "name": "<schedule name>",
  "zones": [
    {
      "id": "<zone id>",
      "name": "<zone name>",
      "type": 1,
      "rooms": [
        {
          "id": "<room id>",
          "therm_setpoint_temperature": 17
        }
      ],
      "modules": []
    }
  ],
  "timetable": [
    {
      "zone_id": "<zone id>",
      "m_offset": 0
    }
  ],
  "selected": true,
  "schedule_type": "therm",
  "schedule_id": "<schedule id>",
  "app_identifier": "app_thermostat_sdbg",
  "home_id": "<home id>",
  "hg_temp": 7,
  "timetable_sunset": [],
  "timetable_sunrise": [],
  "away_temp": 19.5
}
```

The `homesdata` response presents the same schedule as
`therm_schedules[]` with `zones[].rooms_temp[]` entries using
`room_id`/`temp` and with `zones[].id`, `type`, `name`, `modules`, plus
`timetable[]` using `zone_id`/`m_offset`. The iOS sync payload uses
`zones[].rooms[]` with `id`/`therm_setpoint_temperature`. That translation is
the remaining shape change when going from the read model to the save model.

The response was `status: ok` and an empty body. This confirms the existing
`/api/synchomeschedule` endpoint and payload for modifying an existing
schedule. The cache contains only the last eight requests, so it does not
show the `createnewhomeschedule`, `renamehomeschedule` or
`deletehomeschedule` payloads.

## Other findings

- `POST /syncapi/v1/setstate` includes
  `"app_identifier": "app_thermostat_sdbg"` in addition to the
  `home`/`rooms` object. This field is now included by the MiGo client.
- `POST /api/gethomemeasure` takes
  `{"date_begin": ..., "date_end": ..., "scale": "6hours", "home":
  {"id": "...", "modules": [{"type": ["sum_boiler_on"], "bridge": "...",
  "id": "..."}]}}` and returns
  `body.home.modules[].measures[]` with `beg_time`, `step_time` and
  `value` arrays. This is a home-level complement to `getmeasure`.
- `POST /api/addpushcontext` is the MiGo/Apple push registration path. It
  includes a device token and is not required for Home Assistant
  notifications.
- The native iOS client uses `app_thermostat_sdbg`; the settings WebView
  configuration uses `app_thermostat_migo` for its web-app context. The
  fork's base client currently sends `app_thermostat_vaillant`. The detailed
  heating read does not depend on that field, but native writes should be
  aligned with the account's app identifier when implementing schedule
  editing.
- The app preferences plist contains the current home ID and UI state. The
  WebKit directory in this capture has ResourceLoadStatistics/origin data
  rather than the full WebView network cache. The WebView's detailed
  `homesdata` call is not in the native URL cache.

## Next steps

1. Implemented in v0.3.2 via the `sync_schedule` service, including the
   `rooms_temp` to `rooms` translation and current `schedule_id`/`home_id`.
2. Capture create/rename/delete schedule payloads by performing those
   actions on a disposable schedule in the iOS app and re-exporting the app
   data (or capturing the network).
3. If a schedule editor is exposed in Home Assistant, prefer a service
   with the full schedule structure first; a calendar-like UI can follow.
4. Consider `/api/gethomemeasure` for home-level energy/runtime sensors and
   adding `app_identifier` to the `setstate` payload.
5. Obtain the app bundle (or screenshots) for localization strings and any
   native-only screens that are not part of the settings WebView.
