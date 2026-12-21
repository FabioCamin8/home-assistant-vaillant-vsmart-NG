# Changelog — Home Assistant Vaillant vSMART NG

## 0.3.2 — Schedule save service and native app id

- Add `vaillant_vsmart_ng.sync_schedule`, a service that saves/modifies an existing MiGo heating or DHW schedule using the verified `/api/synchomeschedule` payload captured from the iOS app. It accepts the read shape (`zones[].rooms_temp[]`) or the write shape (`zones[].rooms[]`), looks up the existing schedule by id or name, merges overrides and submits the payload.
- Derive the native `app_identifier` from the OAuth client id (`na_client_android_sdbg` → `app_thermostat_sdbg`) and include it in `setstate` and schedule writes. This follows the native iOS app's request shape.
- Add the service description, English/Italian translations and regression tests for payload conversion, lookup, registration and client request shapes.

## 0.3.1 — Detailed MiGo configuration

- Read the MiGo settings WebView's per-home detailed homesdata (`home_id` + `detailed_config=true`) and merge the manual heating curve, heating type, heating algorithm, PID period and hysteresis into the module/home settings. The sparse `getconfigs` response no longer overwrites the detailed module fields.
- Verified against a real SDBG account: `heating_curve_slope=5` (0.5), `pid_algo_period=32` (5 min), `therm_heating_algorithm=pid_algo` and `therm_heating_type=radiator`.
- Keep hysteresis and PID-period entities available only for the selected algorithm.
- Include the detailed homesdata call in the read-only dump helper.

## 0.3.0 — MiGo settings

- Read the Vaillant settings API used by the MiGo app's settings WebView (`getconfigs` and `getreadonlydevicestate`) and expose the missing controls: heating curve, heating type, heating algorithm, hysteresis, PID minimum heating time, DHW setpoint, DHW storage, DHW always-on, heating anticipation, default manual-setpoint duration and per-room temperature offset.
- Add a reset-heating-curve button, the MiGo quick actions (Normal, Away, DHW only, Frost guard, Boost), HVAC OFF, an Away switch, an Away-until datetime entity, relay polarity and an active-schedule select.
- Expose the live `heating_power_request` (0–100 %), room temperature/humidity, boiler mode, water pressure, WiFi/RF signal, firmware and battery-state sensors.
- Add binary sensors for boiler/eBus/maintenance/water-pressure/internal errors, boiler status, gateway/thermostat reachability, Away and scheduled DHW.
- Make the water heater read/write MiGo DHW settings and follow the quick-action operation modes while retaining the legacy vSMART path.
- Merge homesdata static modules, `getconfigs`, `getreadonlydevicestate` and live homestatus records in the same order as the settings web app.
- Keep all MiGo settings reads/writes optional: an unsupported endpoint is logged at debug level and does not affect the existing thermostat, room temperature, boiler status or energy entities.
- Add `scripts/migo_readonly_dump.py`: a read-only, scope-limited, redacting account dump for verifying fields without handing over credentials or a token. It also probes getconfigs filters, getreadonlydevicestate station/home parameters and the legacy device endpoint. Credentials can be supplied through an ignored `migo-creds.txt` template. The redactor removes boiler serials, MAC-keyed house-model keys, room-module MACs, coordinates/altitude and MongoDB `$oid` values.
- Add tests for the settings conversions, request shapes, coordinator merge, schedule helpers, quick-action writes and Home Assistant entity/platform registration. See [docs/MIGO_FEATURES.md](docs/MIGO_FEATURES.md).
- Remaining app-only features are documented in the gap table: schedule editing, room/account management, installer pairing, contact service, thermoregulation v1 and data export.

## 0.2.2 — Manual setpoint end time

- Expose the cloud-reported end of a manual temperature override as the climate entity's `setpoint_end_time` attribute in ISO 8601 UTC. The value is `None` when the schedule is active or the deadline is unavailable.
- A [Marketplace beta test](https://github.com/LEOSCHUMY/home-assistant-vaillant-vsmart-NG/issues/40#issuecomment-7691496246) on Home Assistant 2026.12.2 confirmed that the deadline matched the Vaillant app, updated when the manual target changed, and cleared on return to the schedule.
- Run the current regression environment on Home Assistant 2026.12.2. The declared minimum remains Home Assistant 2024.5.

## 0.2.1 — Climate state, commands and device linkage

### Fixes

- Link each thermostat to its gateway with `via_device_id` instead of the deprecated `via_device`, which Home Assistant 2026.11 reports for every platform and stops accepting in 2027.8. Gateways are now registered during setup, before the platforms, so the link no longer depends on which platform loads first. Home Assistant releases without `via_device_id`, back to the 2024.5 minimum, keep using `via_device`. Device hierarchy and entity IDs are unchanged.
- Send thermostat and boiler commands to the home and room that hold the thermostat, matched by stable module IDs from homesdata (`rooms[].module_ids`), instead of the first home and first room. Accounts with several homes no longer write to the wrong home, which the cloud rejects with HTTP 406 "Nothing to update". A single home, or a single home with a single room, is still used only when homesdata lists no module IDs at all. When homesdata lists module IDs but not this thermostat, or lists it in more than one room, or the placement otherwise stays ambiguous, the command fails with a clear error instead of writing to an arbitrary home. No configuration change is needed.
- Climate mode and target temperature no longer lag one step behind a command. After `set_temperature` or `set_hvac_mode`, the immediate refresh used to show the state from before the command until the next five-minute poll or the next command. The cause, measured on one installation on 2026-11-22: the refresh runs about 0.4 s after the write, when legacy `getthermostatsdata` still reports the previous mode and target (it caught up within 12 s), while `homestatus` already reports the room's new `therm_setpoint_mode` and `therm_setpoint_temperature`.
- The climate now reads `hvac_mode` and the target temperature from the `homestatus` room holding the thermostat, matched by `rooms[].module_ids`, whenever that room reports the schedule (`home`) or `manual` mode. It falls back to `getthermostatsdata` when homestatus is unavailable, unreachable, ambiguous or reports another mode. The away preset still comes from `getthermostatsdata`; its homestatus behavior was not measured.

### Dependencies

- Pin `vaillant-netatmo-api-ng==0.4.0` for both distributions. It exposes `RoomStatus.setpoint_mode` and fixes the home-level heating mode request used for Away and return to schedule.

## 0.2.0 — Next-Gen domain and isolated library

### Breaking changes and existing installations

- The recommended HACS/Marketplace integration now uses domain and directory `vaillant_vsmart_ng`. NG means **Next-Gen**. This is a separate integration setup, not an automatic migration of an original or NG 0.1.x `vaillant_vsmart` entry. Existing devices, entity IDs and automation references are not transferred automatically.
- Existing NG users who want to retain the shared domain should read the [manual compatibility repository](https://github.com/LEOSCHUMY/home-assistant-vaillant-vsmart-NG-manual) before updating. It receives generated output using `vaillant_vsmart`; use only a published compatible release, not a review snapshot. Manual file replacement does not transfer HACS/Marketplace ownership.
- Adopt published `vaillant-netatmo-api-ng==0.3.0`, with isolated imports under `vaillant_netatmo_api_ng`. Older NG components must update their code and dependency together: a library-only upgrade breaks their old imports, including when caused by installing the new-domain integration beside an unchanged old NG component.

### One implementation, two distributions

- Generate HACS-domain and manual-compatible packages from the same canonical source. Python, translations and brand assets are identical; only the manifest domain differs. Derive runtime identity from the installed directory.
- Recommend the HACS/Marketplace version in the README with the icon and installation button; provide a separate manual guide and generated repository with provenance, file hashes, license, changelog and verification workflow. Catalog inclusion remains subject to HACS review.
- Keep existing temperature/heating-state selection, five-minute polling, commands and fallback behavior. The stable library's Python files match the development candidate used in the secondary coexistence test.

### Validation and limitations

- Run the same 37 coordinator/entity regressions per generated variant on HA 2024.5.0/Python 3.12 and HA 2026.11.1/Python 3.14, plus 14 packaging/staging/export checks and platform/config-flow imports. Both use the published PyPI dependency without a source bootstrap; the strict audit includes the NG library.
- Initial coexistence was observed on secondary HA 2026.11.1/Python 3.14.10 with original 0.11.2/library 0.13.1 and the new-domain development candidate: both climates available, 19 entities and 2 distinct devices each, separate libraries, original files unchanged and no shared device registry IDs.
- Prolonged polling and new ON/OFF transitions were deliberately skipped. Every-control behavior, compatible-domain upgrade and rollback remain unverified. This initial setup observation does not establish complete coexistence or a general migration procedure.

### Documentation and support

- Preserve historical shared-domain migration/update reports and distinguish their experimental internal-storage workaround from the new-domain setup. No automatic migration or private-storage editing tool is introduced.
- Add optional Ko-fi support links while keeping contributions, testing and bug reports welcome.

## 0.1.2 — Dependency maintenance and bundled brand icons (2026-11-17)

### Library dependency

- Adopt published `vaillant-netatmo-api-ng==0.2.0` in the integration manifest and both regression environments. The library raises the supported Python baseline to 3.11+ and updates dependency constraints; its thermostat-control Python source is unchanged from 0.1.1. The integration minimum remains Home Assistant 2024.5.
- Field-tested the library candidate on Home Assistant 2026.11.1 / Python 3.14.10 without changing other dependency versions. On 2026-11-17, physical boiler ON at 01:45 and OFF at 02:15 were reflected in selected homestatus readings at the first following polls (01:47:47 and 02:17:53, Europe/Rome), while legacy readings lagged one poll. This covers one installation and does not guarantee general cloud latency.

### Marketplace branding

- Bundle the existing Vaillant vSMART brand icons in the integration's `brand/` directory, including 256×256 and 512×512 PNG variants, as requested during HACS default-catalog review. The images are included in this release; inclusion in the default catalog remains pending review.

### Development and security

- Replace the 2021-era tooling baseline with a current HA 2026.11.1 / Python 3.14 regression environment and a separate, frozen HA 2024.5.0 / Python 3.12 compatibility job. Use a minimal real-HA fixture instead of the version-coupled blueprint test harness.
- Add a failing pip-audit check for the current resolved environment, run on PRs, pushes, a weekly schedule and manual dispatch. Keep its tooling isolated and document that historical compatibility is not a security baseline.
- Group Dependabot version updates weekly, preserve manual review/publication, and explain the separate fork-enablement setting. Update GitHub Actions used by validation and release preparation.

### Documentation

- Restore the upstream vSMART and MiGo setup examples, explain the six authentication fields still required by the setup flow, and distinguish application credentials from account credentials and NG field validation.
- Document the existing Home Assistant 2024.5 minimum with isolated 2024.5.0 regression checks, distinguish CI tests from 2026.11.1 field observations, and explain the applicable Marketplace metadata.
- Correct the contributor test command to the three maintained regression modules; identify the remaining legacy blueprint tests.

## 0.1.1 — Heating status and firmware compatibility

### Fixed

- Prefer the home-scoped module `boiler_status` from the same `homestatus` response as room temperatures for `hvac_action`. Match stable module IDs, preserve explicit `False`, reject ambiguous mappings, and fall back to the legacy endpoint when the current state is unavailable. Build fresh readings on every poll.
- Convert firmware `sw_version` values to strings for Home Assistant device metadata, preserving unavailable values as `None`. Applies to device, module, program and measurement entities without changing identifiers or control behavior.

### Dependencies

- Use the published [`vaillant-netatmo-api-ng==0.1.1`](https://pypi.org/project/vaillant-netatmo-api-ng/0.1.1/) package, which exposes room readings and module boiler states in one uncached snapshot. No development Git pin is required.

### Validation

- Verify the definitive integration files and library `0.1.1` on a vSMART installation, including a natural ON/OFF cycle on 2026-11-12. Heating activity matched the physical boiler at the first polling cycle after each transition while the legacy endpoint still reported the previous state. This covers one installation and does not establish a general cloud-latency guarantee.
- Keep the five-minute polling interval, boiler commands, schedules, target temperatures, system-mode precedence and entity identifiers unchanged. Regression tests cover explicit `False`, absent states, home/module mapping and failed polling cycles.

### Documentation

- Document the **experimental** original-to-NG Marketplace migrations tested with NG `0.1.0` on Home Assistant 2026.11.1. Preserve their scope and limitations; the `0.1.1` heating-state validation is separate from Marketplace migration and update testing.
- Align README, Marketplace information and migration guidance with NG release versioning, published dependencies and the tested behavior.

## 0.1.0 — First NG release (published 2026-11-11)

This fork starts its own version numbering at `0.1.0`, separate from the upstream integration, with the public name **Vaillant vSMART NG** in Home Assistant and HACS. The technical domain remains `vaillant_vsmart` to retain existing configurations. The first NG release depends on the published `vaillant-netatmo-api-ng==0.1.0` Python library.

### Fixed

- Prefer the room's measured temperature from Vaillant `homestatus` for the climate entity; previously, the legacy `getthermostatsdata` temperature could lag behind the Vaillant app.
- Match rooms to `NAThermVaillant` thermostat modules via `homesdata` room `module_ids`, without assuming room order or a single-room installation.

### Reliability

- Fall back to the existing `module.measured.temperature` when `homestatus` fails, is unavailable, contains no usable temperature, reports an unreachable room, or gives an ambiguous mapping.
- Keep the coordinator's five-minute polling interval, boiler commands, target temperatures, schedules, HVAC modes and energy/duration measurements unchanged.
- Use the published [`vaillant-netatmo-api-ng==0.1.0`](https://pypi.org/project/vaillant-netatmo-api-ng/0.1.0/) package; the temporary Git commit pin is no longer needed.

### Diagnostics

- Retain opt-in DEBUG logging of the temperature source (`homestatus` or legacy fallback) and numeric values, without device IDs or credentials. Normal operation can use `custom_components.vaillant_vsmart: info` and `vaillant_netatmo_api.thermostat: warning` in Home Assistant's `logger` configuration.
- Log a warning when `homestatus` is unavailable without exposing the exception body.

### Installation and migration

- The original integration and NG share the `vaillant_vsmart` domain and installation directory: they **must not be installed side-by-side**.
- Document backup, existing entity-ID checks, controlled manual replacement, and rollback in [MIGRATION.md](MIGRATION.md).
- Home Assistant 2026.11+ uses the integrated Marketplace for custom repositories; older installations may use HACS. Adding the NG repository does **not** complete migration or guarantee that the Marketplace can transfer the installation from the upstream repository.
- The original-to-NG Marketplace/HACS migration remains **unvalidated**, so no uninstall/install sequence is recommended for existing installations until it has been tested on a secondary instance.
- A GitHub commit hash offered by Marketplace **before a tagged NG release** is a development snapshot, not the `v0.1.0` release.

### Release process

- Integration version is declared in `custom_components/vaillant_vsmart/manifest.json` and starts at `0.1.0`.
- Replace inherited automatic semantic-release (pushes to `dev` / `master`) with a manual release-preparation workflow that validates the manifest version but does not create tags or publish releases.
- GitHub Release `v0.1.0` is published separately through an explicit manual action. The release should point to the reviewed integration commit and include the migration limitations above; a successful workflow alone does not publish it.

### Validation

- Automated regression tests and GitHub Actions Pytest, Ruff, Hassfest and HACS validations passed with the published NG 0.1.0 dependency.
- Tested on a live Vaillant eRELAX/vSMART device with Home Assistant 2026.11.0, including an overnight run on 2026-11-10/11: 169 successful coordinator updates observed, all selecting `homestatus`, no fallback and no update errors in the supplied log. User checks confirmed alignment with the official Vaillant app after scheduled polling.

---

## Original upstream release history (Mislav Mandarić)

The entries below are retained for attribution and historical reference. They are **not** NG integration releases.

## [0.11.2-dev.1](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/compare/v0.11.1...v0.11.2-dev.1) (2025-10-25)


### Bug Fixes

* update Config import to use ConfigType from helpers.typing ([#424](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/issues/424)) ([95eacd5](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/95eacd532be19b158971db505f70de054e9bfcd6))

## [0.11.1](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/compare/v0.11.0...v0.11.1) (2025-08-01)


### Bug Fixes

* Make measurements optional ([c4bdb7f](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/c4bdb7f3e3fed8251526ab5a0a7bf04705434cb7))
* Proper API usage for water heater ([b3e0111](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/b3e0111fb7c225df8b2bdb641f665eff69d9a402))
* Use new APIs for making changes ([#417](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/issues/417)) ([1d64033](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/1d640333b9dfbe5c9fa625d79fba683f4a085f61))

# [0.11.0](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/compare/v0.10.0...v0.11.0) (2025-01-05)


### Bug Fixes

* Update docs ([e0b8061](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/e0b806184f44a0fb8297ad8464aedc9681241e4a))


### Features

* Default setpoint duration config ([#410](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/issues/410)) ([6d7858c](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/6d7858ca980d8349f12653cd4d1b1472d9dedab7))

# [0.11.0-dev.1](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/compare/v0.10.0...v0.11.0-dev.1) (2025-01-05)


### Features

* Default setpoint duration config ([#410](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/issues/410)) ([6d7858c](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/6d7858ca980d8349f12653cd4d1b1472d9dedab7))

# [0.10.0](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/compare/v0.9.0...v0.10.0) (2024-07-02)


### Bug Fixes

* homeassistant.components deprecations ([#336](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/issues/336)) ([0baa2a3](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/0baa2a3cda8382092f4cd6e8385ed7a6e48eb8de))


### Features

* Add new sensor for outdoor temperature ([#344](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/issues/344)) ([58f51b1](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/58f51b16249f1199554ff921af1a432fb9abfa18))
* Improve energy consumption implementation with additional sensor for duration of boiler being on ([#343](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/issues/343)) ([a581a77](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/a581a77c824894b8f72f9edff55dcc0e3dfac3cf))
* Separate hwb switch for boiler device ([#345](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/issues/345)) ([a867e16](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/a867e16fb98149b301d75c13b662839fb0410e60))

# [0.10.0-dev.3](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/compare/v0.10.0-dev.2...v0.10.0-dev.3) (2024-06-30)


### Features

* Separate hwb switch for boiler device ([#345](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/issues/345)) ([a867e16](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/a867e16fb98149b301d75c13b662839fb0410e60))

# [0.10.0-dev.2](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/compare/v0.10.0-dev.1...v0.10.0-dev.2) (2024-06-30)


### Features

* Add new sensor for outdoor temperature ([#344](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/issues/344)) ([58f51b1](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/58f51b16249f1199554ff921af1a432fb9abfa18))

# [0.10.0-dev.1](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/compare/v0.9.1-dev.1...v0.10.0-dev.1) (2024-06-30)


### Features

* Improve energy consumption implementation with additional sensor for duration of boiler being on ([#343](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/issues/343)) ([a581a77](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/a581a77c824894b8f72f9edff55dcc0e3dfac3cf))

## [0.9.1-dev.1](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/compare/v0.9.0...v0.9.1-dev.1) (2024-06-27)


### Bug Fixes

* homeassistant.components deprecations ([#336](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/issues/336)) ([0baa2a3](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/0baa2a3cda8382092f4cd6e8385ed7a6e48eb8de))

# CHANGELOG



## v0.9.0 (2023-12-10)

### Chore

* chore: Update semantic release github action ([`88bd61c`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/88bd61c4f5541e04a7062b0c1bf4817e584de785))

* chore(deps): bump python-semantic-release/python-semantic-release from 7.32.2 to 7.33.2 (#253)

Signed-off-by: dependabot[bot] &lt;support@github.com&gt;
Co-authored-by: dependabot[bot] &lt;49699333+dependabot[bot]@users.noreply.github.com&gt; ([`bc355d4`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/bc355d452068913a9955a9169561456e7488beed))

### Feature

* feat: Documentation and translations (#266) ([`1e6dee2`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/1e6dee263495952134d187b590c278e216a4d3f9))

* feat: Separating entities into two devices, with new entity naming conventions (#265)


BREAKING CHANGE: This release adds separates entities into two devices, and adds a default device for the boiler. With the addition of this new boiler entity, two old entities are removed (switch for turning on hot water boost and number representing boiler water temperature).

In addition to these changes, all entities are refactored to use new naming conventions for entities. This is not a breaking change for existing systems, but uninstalling and reinstalling the integration will rename some entities and their IDs. ([`0733992`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/07339921c03d925782dbacf676e504f2c516645a))


## v0.8.0 (2023-01-07)

### Feature

* feat: Support for domestic hot water temperature config ([`c70a295`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/c70a2957d3a2a2c99cafb8c3644ffcdeaa442de7))

### Fix

* fix: Change HVAC action to be based on the status of the boiler instead of calculating it from the temperatures ([`35399de`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/35399def930d0a2ed012a3e057899cc91fa270c9))


## v0.7.0 (2023-01-06)

### Feature

* feat: add spanish translation

Translated user &amp; reauth. Didn&#39;t translate error and abort since it uses predefined HA Core translations. ([`5c7511a`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/5c7511a11d49edb1a67423a17543534792a495a0))

### Unknown

* Merge pull request #216 from teosoft0/master

feat: add spanish translation ([`291d47d`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/291d47d70058c1a1cf26dee17f38ca191fb42ace))

* Update custom_components/vaillant_vsmart/translations/es.json

Co-authored-by: Jesús Alberto Muñoz Mesa &lt;48921408+jmunoz94@users.noreply.github.com&gt; ([`abb1cfd`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/abb1cfd8c825d136cc7166700a45e6e248198038))

* Add error and abort translations ([`9523a69`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/9523a691080c2c2d53f39a53b02a0654e7db5ae7))

* Merge pull request #207 from MislavMandaric/chore/sponsorships

Create FUNDING.yml ([`a543fb2`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/a543fb29466d6a67b611469e0f2f53d796715c2b))

* Create FUNDING.yml ([`d869acb`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/d869acb12bb2bb91ef7bd6442d0101c18815ba21))


## v0.6.3-beta.3 (2022-11-07)

### Fix

* fix: Resolve issue with hass variable not being passed to entity registry because of the wrong helper usage ([`904fc4f`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/904fc4fa34f1e0b6c467852ee34dc36464269dae))

### Unknown

* Merge pull request #201 from MislavMandaric/fix/entity-registry-syntax

Entity registry missing hass param ([`b766be0`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/b766be038821f751870cc50e6d4b5acc23ddd3be))


## v0.6.3-beta.2 (2022-11-07)

### Fix

* fix: Replace deprecated async_get_registry call with async_get ([`05fd8a6`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/05fd8a6b2eb50ffba62a0b0f0a549de8f075cbc6))

### Unknown

* Merge pull request #200 from MislavMandaric/fix/deprecated-async-get

Deprecated async_get_registry ([`a3676c5`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/a3676c53a8dbb4c6f7b87ffbe318c896fd97f615))

* Merge pull request #103 from pepsonEL/patch-1

Add Polish translation ([`b1a4f04`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/b1a4f046d7adeaab22f2d15ae8f4314c55e26c73))


## v0.6.3-beta.1 (2022-11-05)

### Fix

* fix: Update minimum HA version to 2022.11 because new temperature enum which replaces deprecated constants is used ([`f72c0e7`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/f72c0e785752b3bd04005738112090171cb3d3d1))

* fix: Replaces temperature constant with temperature enum ([`8042aa3`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/8042aa37b5f8bcb4497ddb18ca5486da949d9603))

* fix: Adds integration_type to manifest ([`aacd662`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/aacd662839820ea53bbec2a6d3211dc444961b85))

* fix: Replace async_setup_platforms with async_forward_entry_setups ([`fc8876a`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/fc8876a714564e6907371c050f492ab395a29fc2))

### Unknown

* Merge pull request #197 from MislavMandaric/fix/deprecation-fixes

Deprecation fixes ([`c2a3497`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/c2a3497c0962c660d89b014effb0caa1322c1e9d))


## v0.6.2 (2022-11-05)

### Fix

* fix: Parallel run of prerelease and release because release can&#39;t be triggered from multiple branches ([`6cbcc44`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/6cbcc44d789d262466cff5b1d59acd78fd169369))


## v0.6.2-beta.1 (2022-11-05)

### Fix

* fix: Update to new versions of semantic release ([`944d387`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/944d387941c5887a766950c09463bc09772f2f6a))


## v0.6.1 (2022-11-05)

### Ci

* ci: Add prerelease job for creating semantic release prereleases ([`9ab49b7`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/9ab49b7bc5de05b1a9029e91f1eed20cbdae5fce))

### Fix

* fix: Remove reading measure data manually and use new version of API which syncs data on each getthermostatsdata call to get up-to-date data instead of cached one ([`0aa28ab`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/0aa28abcd43e3d0729755ec2927420d96a53ca07))

* fix: Use proper est_setpoint_temp value for target temperature and fallback to setpoint_temp if it doesn&#39;t exist ([`e4b02d1`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/e4b02d1e0a8422ac5489590ff18a52cd6625342f))

### Unknown

* Merge pull request #198 from MislavMandaric/fix/stale-data

Stale data ([`b628d24`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/b628d24deec61a2e83dea3c1855419dba03cfa56))

* Merge pull request #199 from MislavMandaric/chore/prerelase-support

Prerelease support ([`821d755`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/821d7557951857abf42d748d419d52df63b1ff1f))


## v0.6.0 (2022-07-16)

### Chore

* chore: Remove ignore of brand validation in hacs action ([`f147fbc`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/f147fbc7fd3d6961fa9dbd00d4f6df11c44d4b5d))

### Feature

* feat: Updates docs and prepares hacs.json for publishing ([`dbfaaea`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/dbfaaeaf84de3b93899f24a6afda1a3e67aac7d7))

### Unknown

* Merge pull request #138 from MislavMandaric/feat/hacs-default-prep

Updates docs and prepares hacs.json for publishing ([`00207dd`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/00207dd5747ae59d739565e0c716ea1eb1b161da))

* Merge pull request #112 from MislavMandaric/chore/hacs-action-ignore

Removal of ignore for brand validation in HACS action ([`697ebbe`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/697ebbe943230039ab7b9116d99f3d238284d93e))


## v0.5.1 (2022-05-15)

### Chore

* chore: Updates docs ([`b348396`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/b348396ab8a7561856c75be467cb58f4c9720b88))

### Fix

* fix: Replaces deprecated constants with enums ([`5c202fe`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/5c202fec5f323356615f18cb6f4aa83caeddc4f5))

### Unknown

* Merge pull request #111 from MislavMandaric/fix/remove-deprecated-constants

Replacing deprecated constants with enums ([`bd119d7`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/bd119d71bcbc4fac4d681909ea182d514d976662))

* Merge pull request #99 from alexbelgium/patch-2

docs: add Vaillant and Migo parameters in readme ([`1c6cb56`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/1c6cb56f5133395138c9d54b75ceb9543bcfe443))


## v0.5.0 (2022-04-18)

### Chore

* chore: Improves logging. ([`7cd0a9b`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/7cd0a9bd6670701719e5c99b690b72d55a5f5381))

### Documentation

* docs: removed secret key ([`fa7d5fe`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/fa7d5fed45118ba808430c564c638db26e04b7bb))

* docs: add Vaillant and Migo parameters in readme

Description of basic informations. Method to obtain client credentials is aligned with the integration help text. ([`6549a0d`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/6549a0d9b8a95f68643ba1692d134f7468bc4cae))

### Feature

* feat: add french translation ([`6804fe5`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/6804fe594ac0dace1a5d3734b769f45c8cbb1a19))

* feat: Improves existing translations by using predefined HA Core translations and adds new reauth translations. ([`da6b9f9`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/da6b9f9c3284713f7bc07cd0a85f8d32f6f64eb8))

* feat: Adds reauth handler in config flow which is triggered by unauthorized error from the API. ([`e7ea00b`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/e7ea00b414e742be83a471b2d78086777db26140))

### Unknown

* Add Polish translation

Add Polish translation ([`75d24d1`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/75d24d1e4658cb74492e856659509dab0bfa753b))

* Merge pull request #98 from alexbelgium/patch-1

feat: add french translation ([`fbbd7f9`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/fbbd7f95c0ce541d6cb8780e190d85ca0e8e17d6))

* Merge pull request #97 from MislavMandaric/feat/reauth

Adds reauth step to config flow ([`9420a18`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/9420a182cbdf553b22239e977d65e6af158fb322))


## v0.4.1 (2022-04-08)

### Chore

* chore: Updates devcontainer and cleans up scripts. ([`011e475`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/011e47593f6e0f90327a4658983867bb8094322f))

### Fix

* fix: Fixes issue when comparing temperatures in case setpoint temperature is not set, like in summer mode ([`a00ead5`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/a00ead5ee6d36677eca84885d97160bc0b6c2a5c))

* fix: Removes custom title translation for configuring the integration through the UI ([`bb471f4`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/bb471f40ba42ffeab072b4964619a9b34cc45910))

* fix: Replaces deprecated entity config consts with new enum with the same purpose ([`ef18d97`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/ef18d97db6741b2ec768c22a85799c65196b12b1))

### Unknown

* Merge pull request #93 from MislavMandaric/fix/summer-action

Setpoint temperature none compared to current temperature ([`63f4519`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/63f4519862d6951db112404016b9650a68791ed7))

* Merge pull request #92 from MislavMandaric/fix/entity-category

Fix for entity categories ([`530bf92`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/530bf92112bdadb196bb879ab4d6c9e5c5720926))


## v0.4.0 (2022-02-20)

### Feature

* feat: Changes start time for measure api to 1h instead of 30mins ([`d7a3daa`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/d7a3daaa89bbf7b7562cf5e9ed23c0b5e999e565))

* feat: Adds debug log for changes of temp measurements ([`cfc81b6`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/cfc81b6bacad69f169c0864b92aadcd5faa38586))

### Unknown

* Merge pull request #64 from MislavMandaric/fix/temp_measures

Updates of temp measurement config ([`6b1d379`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/6b1d379dd3d8acda33d49cf1be29bc5851ff6cc3))


## v0.3.0 (2022-01-22)

### Feature

* feat: Adds getting temperature data from real time measure API ([`e89a3f0`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/e89a3f05fb6f69c3a4948ef32193f2cd30d1992c))


## v0.2.4 (2022-01-02)

### Fix

* fix: Updates library to new version which contains cache control updates ([`99f944c`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/99f944c34f0e8b00f0fbf9dba7ffed4462730c42))

### Unknown

* Merge pull request #45 from MislavMandaric/fix/cache-lib-upgrade

Library upgrade to fix caching issues ([`8740460`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/874046043597ce4cbb29b858d5ecfd0feb1e6c3d))


## v0.2.3 (2021-12-31)

### Fix

* fix: Adds no-cache cache control header to all http requests to Vaillant API. ([`f6a1235`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/f6a12352d9c9602012d7a8ded8ed425f802fa08b))

### Unknown

* Merge pull request #44 from MislavMandaric/fix/no-cache-httpx

Cache control headers ([`c361899`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/c36189919c855fe09cd3c361d1cc9921e9064187))


## v0.2.2 (2021-12-29)

### Fix

* fix: Adds debug logging to the climate entity when writing to HA state. ([`29a4e4a`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/29a4e4a3f1f19fda2f611b79ebd0a0e1a5ca87a9))

### Unknown

* Merge pull request #42 from MislavMandaric/fix/poll-debugging

Debug for climate state update ([`91db650`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/91db650c1eec194c7e60b864da8dca933cc118bf))


## v0.2.1 (2021-12-03)

### Fix

* fix: Fixes crash when schedule contains custom profile ([`42449fd`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/42449fd36a0727a613aa933c6195ac6a3b56fd26))

### Unknown

* Merge pull request #30 from MislavMandaric/fix/custom-profiles-bug

Fix for error when schedule contains custom profile ([`4350d97`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/4350d97d5feb32fc6aac805a0bacc603c357dccf))


## v0.2.0 (2021-12-02)

### Chore

* chore: Updates library to the new version and refactors select entity to use names instead of IDs ([`bba006b`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/bba006bc3d4435e2b5f25936ec4794a0cfa335ee))

### Documentation

* docs: Adds credits for people who contributed API docs to readme ([`6b940d4`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/6b940d47910c4ac45576c91815c6110033284cad))

### Feature

* feat: Adds dummy updated websocket handler ([`7973553`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/7973553ddf734c2855e9b644c8935ff06b4e50ae))

* feat: Changes websockets to use vaillant vsmart specific domain url ([`e2a4dc5`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/e2a4dc5da92866edfbd7d2535816a427d928d9c9))

* feat: Adds POC backend for supporting scheduler-card Lovelace cards ([`9f8efef`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/9f8efef8ff74fd7a4311b37f87f0a4c4ab895eb4))

* feat: Adds profile select entity which shows currently active profile for a schedule ([`273ee17`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/273ee17b4c97d863f0d2f2b7627f594bcf96dba2))

* feat: Adds switch entity for each schedule defined for a thermostat ([`cf6b108`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/cf6b1084db8b1c9547c710e153e3585c828dc594))

### Fix

* fix: Changes select schedule entity to type diagnostic ([`1384e45`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/1384e45ee4453cc59ff73286cdc0eaa67342fe1c))

### Unknown

* Merge pull request #28 from MislavMandaric/fix/diagnostic-select

Selected entity as diagnostic ([`5d8073c`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/5d8073c7864a882e25d13bc909ccc56f3106819b))

* Merge pull request #26 from MislavMandaric/feat/schedule-backend

Support for scheduler-card ([`76a1bb7`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/76a1bb7d9ef3b4080224f6af8e598fc1b5900f62))

* Merge pull request #23 from MislavMandaric/feat/schedule-entities

Adding support for schedules in HA ([`7ce9928`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/7ce99280ee2ebf5c601a9eb30817bf7d259df540))


## v0.1.1 (2021-11-19)

### Fix

* fix: Fixes automated release config. ([`06193b0`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/06193b0f531d7df25f0c06571336f3640ae097bf))


## v0.1.0 (2021-11-19)

### Chore

* chore: Attempt at fixing semantic release config ([`c6ff0e9`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/c6ff0e9136a6faf810e5662fb8f857e4b910899f))

* chore: Removes unnecessary translations ([`91af8c7`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/91af8c7f7f7f92adf1311111379e3b92d4116c2c))

* chore: Updates the docs with new platforms info ([`a5be2b4`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/a5be2b4ee14094fb96c80b46d457ad67ba247406))

* chore: Adds custom repository info to the readme ([`0097405`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/009740573c7c26e4a39b38a131c98cdda23e8313))

* chore: Updates github actions setup ([`6b0a17d`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/6b0a17d5a8524f3ca53caa70a30c1838e2b903c3))

* chore: Updates hacs info installation instructions to be consistant with the readme ([`71b461b`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/71b461b3283857d8036858027161009e8f02529e))

* chore: Updates documentation and hacs config ([`c14e1df`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/c14e1dffb6184e385a5354a4c6d5fc248141b47b))

* chore: Updates docs ([`8ca6635`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/8ca66354a4f89ab7aa7970f90691173c0592775c))

* chore: Updates the dev environment ([`bbce0ec`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/bbce0ec5dae2c55eb0f2ba336bcb2b9d5a2756cb))

### Feature

* feat: Adds battery level sensor ([`0a89d09`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/0a89d09e86c9c8f38c0e4eafe2f9e68803e33a94))

* feat: Adds entity category to HWB switch ([`91c65a7`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/91c65a77f40adf84b831eb45b41a203c4f624ee5))

* feat: Upgrades api library to new version without authlib, refactors integration to use it ([`bacd6af`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/bacd6afb9789ea2b9cc8fdbbeea593aa849fc51b))

* feat: Improves error handling and logging; updates library with better timeouts and request retries ([`878f455`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/878f455ce7531024f3d3ce353b385721cfc2745d))

* feat: Adds HWB switch to the component ([`6b9910e`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/6b9910eb53fd2eb1755ff763012af8377940725c))

* feat: Adds translations ([`e8def47`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/e8def47e0c5bae5c201dd1ef7bcd28a769d18af6))

* feat: Adds manifest ([`ef3ea0d`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/ef3ea0d39131fd1d5222baa4bbbd5d1b5138ae54))

* feat: Refactors and adds required integration code ([`ad34ebf`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/ad34ebfd67242d97a93b7b85f66af1db40e87919))

### Fix

* fix: Fixes switch import issue ([`5d9159e`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/5d9159e05ef1497bb4537c878b46053e17586a57))

* fix: Updates library to include sanitized logging ([`1bbe3be`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/1bbe3bebc1741cdd831df8a10d1a37926e4e6373))

### Unknown

* Merge pull request #22 from MislavMandaric/chore/translations-fix

Fixes translations ([`7131ca2`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/7131ca24e89d54d2e7531472acbce09577287718))

* Merge pull request #16 from MislavMandaric/feat/battery-sensor

Battery level sensor ([`c2c8f95`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/c2c8f958dd8571404549992714b4db9435af45af))

* Merge pull request #3 from MislavMandaric/dependabot/pip/pytest-homeassistant-custom-component-0.4.4

Bump pytest-homeassistant-custom-component from 0.4.0 to 0.4.4 ([`c78c60e`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/c78c60e4464293bb63c06ce22b3ca2886b346655))

* Bump pytest-homeassistant-custom-component from 0.4.0 to 0.4.4

Bumps [pytest-homeassistant-custom-component](https://github.com/MatthewFlamm/pytest-homeassistant-custom-component) from 0.4.0 to 0.4.4.
- [Release notes](https://github.com/MatthewFlamm/pytest-homeassistant-custom-component/releases)
- [Changelog](https://github.com/MatthewFlamm/pytest-homeassistant-custom-component/blob/master/CHANGELOG.md)
- [Commits](https://github.com/MatthewFlamm/pytest-homeassistant-custom-component/compare/0.4.0...0.4.4)

---
updated-dependencies:
- dependency-name: pytest-homeassistant-custom-component
  dependency-type: direct:production
  update-type: version-update:semver-patch
...

Signed-off-by: dependabot[bot] &lt;support@github.com&gt; ([`a5bb7c1`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/a5bb7c10a6c0e909dd5f30b63626f4f6431caa93))

* Project initialized with cookiecutter and blueprint template ([`51d9399`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/51d9399794a5b3518e192863cf971c5517f3a834))

* Initial commit ([`f5331e3`](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart/commit/f5331e379ebed2f228c85b164b3538bc86a1c331))
