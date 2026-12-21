# Vaillant vSMART NG (Next-Gen) for Home Assistant

[![GitHub Release](https://img.shields.io/github/v/release/LEOSCHUMY/home-assistant-vaillant-vsmart-NG?style=for-the-badge)](https://github.com/LEOSCHUMY/home-assistant-vaillant-vsmart-NG/releases)
[![License](https://img.shields.io/github/license/LEOSCHUMY/home-assistant-vaillant-vsmart-NG?style=for-the-badge)](LICENSE)
[![Support development on Ko-fi](https://img.shields.io/badge/Ko--fi-Support%20development-FF5E5B?logo=ko-fi&logoColor=white&style=for-the-badge)](https://ko-fi.com/LEOSCHUMY)

> [!IMPORTANT]
> **Breaking domain change from 0.2.0**
>
> Vaillant vSMART NG uses the `vaillant_vsmart_ng` integration domain from version 0.2.0 onwards.
>
> Users of previous NG versions who wish to retain their existing configuration, entity IDs and history should refer to the [manual compatibility distribution](https://github.com/LEOSCHUMY/home-assistant-vaillant-vsmart-NG-manual).

> **Unofficial and independent:** this project is not affiliated with, authorized, sponsored or endorsed by Vaillant or Netatmo. It is a community-maintained integration distributed under the MIT License.

**Vaillant vSMART NG (Next-Gen)** is a Home Assistant integration for compatible Vaillant vSMART heating systems, based on the original integration by Mislav Mandarić.

It uses the Vaillant cloud's `homestatus` endpoint to improve the synchronization of room temperature, target temperature, operating mode and heating activity, with a legacy fallback when needed.

## Features

| Platform | Functionality |
| --- | --- |
| Climate | Room temperature, target temperature, heating status and thermostat controls |
| Number | Default setpoint duration |
| Select | Active heating schedule |
| Sensor | Battery status and boiler energy/duration measurements |
| Switch | Heating schedules and hot water boost |
| Water heater | Domestic hot water monitoring and control |

Additional improvements include:

- Improved synchronization of heating status and target temperature.
- Multi-home command routing.
- Thermostat and gateway device hierarchy.
- Coexistence with the original Vaillant vSMART integration.

Polling occurs approximately every five minutes. Available entities and controls depend on your equipment and API capabilities.

### MiGo / Vaillant settings (this fork)

This fork reads the Vaillant settings API used by the MiGo app's settings
WebView (`getconfigs` + `getreadonlydevicestate`) and adds the missing
controls:

| Platform | Added entities |
| --- | --- |
| Number | Heating curve, hysteresis threshold, PID minimum heating time, DHW setpoint, per-room temperature offset |
| Select | Heating type, heating algorithm, DHW storage mode, active heating schedule, relay polarity |
| Switch | Heating anticipation, DHW always on, Away |
| Button | Reset heating curve |
| Sensor | Heating power request (0–100 %), room temperature/humidity, boiler mode, water pressure, WiFi/RF signal, firmware, battery state |
| Binary sensor | Boiler/eBus/maintenance/water-pressure/internal errors, boiler status, reachability, Away, scheduled DHW |
| Climate | MiGo quick actions: Normal, Away, DHW only, Frost guard, Boost; HVAC OFF |
| Datetime | Away until a date/time (when the HA version supports the platform) |
| Water heater | MiGo DHW quick-action operation modes |

The entities are created only when those endpoints return data, so accounts
that do not expose the MiGo/Vaillant settings keep the upstream vSMART
behaviour. The heating curve is the app's *Curva di riscaldamento*: UI
0.0–5.0 in 0.1 steps, stored by the API as `slope × 10`.

The verified `synchomeschedule` payload is now exposed through the
`vaillant_vsmart_ng.sync_schedule` service for editing an existing heating
or DHW schedule. The remaining app gaps are schedule creation/deletion,
account/room/installer management and data export. The full per-feature gap table is
in [docs/MIGO_FEATURES.md](docs/MIGO_FEATURES.md).

For live validation without giving write access, run
[scripts/migo_readonly_dump.py](scripts/migo_readonly_dump.py) locally and
share the redacted JSON. It requests only `read_thermostat`, calls only read
endpoints and stores no token. See
[docs/MIGO_READONLY_VERIFICATION.md](docs/MIGO_READONLY_VERIFICATION.md).

For collecting evidence from the iOS app (App Store bundle, app data or a
network capture), see
[docs/MIGO_IOS_EXTRACTION.md](docs/MIGO_IOS_EXTRACTION.md).

See [docs/MIGO_FEATURES.md](docs/MIGO_FEATURES.md) for the decompiled endpoint
inventory, the settings field mapping and the verification status.

### Manual setpoint end time

Starting with version `0.2.2`, the climate entity exposes `setpoint_end_time`
as an ISO 8601 timestamp in UTC when the Vaillant cloud reports the end of a
manual temperature override. You can use it in a dashboard and convert it to
local time. The attribute is `None` when the thermostat follows its schedule
or when the cloud does not provide a usable deadline.

## Installation

### HACS custom repository (this MiGo fork)

1. In HACS open **Integrations → ⋮ → Custom repositories**.
2. Add `https://github.com/FabioCamin8/home-assistant-vaillant-vsmart-NG`
   with category **Integration**.
3. Install **Vaillant vSMART NG MiGo** (release `v0.3.2`).
4. Restart Home Assistant and add the integration with the MiGo credentials.

### HACS / Marketplace — recommended

Vaillant vSMART NG is available in the HACS default catalog.

[![Open Vaillant vSMART NG in HACS or Marketplace](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=LEOSCHUMY&repository=home-assistant-vaillant-vsmart-NG&category=integration)

1. Open HACS or Marketplace.
2. Search for **Vaillant vSMART NG**.
3. Install the latest stable release.
4. Restart Home Assistant.
5. Go to **Settings → Devices & services → Add integration**.
6. Select **Vaillant vSMART NG** and complete the configuration.

### Manual compatibility installation

The [manual compatibility distribution](https://github.com/LEOSCHUMY/home-assistant-vaillant-vsmart-NG-manual) is available for existing NG users who wish to retain the `vaillant_vsmart` domain.

Existing configurations, entity IDs and automations are not automatically migrated between domains. When upgrading older NG installations, update the component and its Python library requirement together to ensure namespace compatibility.

## Configuration

The integration requires the following application and account credentials.

| Field | Vaillant vSMART | MiGo |
| --- | --- | --- |
| Client ID | `na_client_android_vaillant` | `na_client_android_sdbg` |
| Client secret | Application client secret | Application client secret |
| Username | vSMART account username | MiGo account username |
| Password | vSMART account password | MiGo account password |
| User prefix | `vaillant` | `sdbg` |
| App version | `1.0.4.0` | `1.3.0.4` |

Use matching application credentials for your device. The application client secret is distinct from your account password.

The App version refers to the application used for cloud authentication.

For further information, see the [Home Assistant community discussion](https://community.home-assistant.io/t/added-support-for-vaillant-thermostat-how-to-integrate-in-official-release/31858).

Keep your credentials, client secrets and authentication tokens private.

## Compatibility and verification

- **Minimum Home Assistant version:** 2024.5.
- Automated regression tests cover both minimum and current Home Assistant environments.
- Both integration variants use the same [Next-Gen Python library](https://github.com/LEOSCHUMY/vaillant-netatmo-api-NG).

A compatible account and internet connection are required. MiGo compatibility, manual upgrades and rollback have not been verified on real installations.

## Documentation

- [Changelog](CHANGELOG.md)
- [Contributing guidelines](CONTRIBUTING.md)
- [AI contributor guidelines — AGENTS.md](AGENTS.md)
- [Security and dependency management](SECURITY.md)
- [Manual compatibility distribution](https://github.com/LEOSCHUMY/home-assistant-vaillant-vsmart-NG-manual)
- [Compatibility and verification report](docs/COEXISTENCE_TEST.md)

## Contributing and maintenance

This project is maintained by **[LEOSCHUMY](https://github.com/LEOSCHUMY)**.

Bug reports, suggestions, testing and pull requests are welcome. Please read [CONTRIBUTING.md](CONTRIBUTING.md) before submitting changes.

AI-assisted development follows the guidelines in [AGENTS.md](AGENTS.md), including Conventional Commits, testing requirements and the release process.

ChatGPT (OpenAI) assists with development, code review and documentation. Project decisions and releases remain the responsibility of the maintainer.

## Support development

If you find this integration useful, consider supporting its development on [Ko-fi](https://ko-fi.com/LEOSCHUMY).

Contributions, testing and feedback are equally welcome.

## Credits

Based on the original [Vaillant vSMART integration by Mislav Mandarić](https://github.com/MislavMandaric/home-assistant-vaillant-vsmart).

Special thanks to the original contributors and projects:

- [oncleben31](https://github.com/oncleben31/cookiecutter-homeassistant-custom-component) — Home Assistant Custom Component Cookiecutter.
- [Ludeeus](https://github.com/custom-components/integration_blueprint) — integration blueprint.
- [pjmaenh](https://github.com/pjmaenh/home-assistant-vaillant) — original Vaillant integration.
- [philippelt](https://github.com/philippelt), [jabesq](https://github.com/jabesq), [samueldumont](https://github.com/samueldumont) and [superbunika](https://github.com/superbunika) — contributions and API research.

## License

This project is distributed under the [MIT License](LICENSE).
