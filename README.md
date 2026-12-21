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

### Boiler operating modes (0.2.3)

Use `water_heater.set_operation_mode` on the **water heater** entity to change the boiler's system mode.

| Operation | Boiler mode |
| --- | --- |
| `heating` | Winter (heating and domestic hot water) |
| `hot_water_only` | Summer (domestic hot water only) |
| `stand_by` | Frost protection |

The climate entity's `auto` and `heat` settings control the room schedule and manual setpoint separately. Changing the boiler mode can interrupt space heating. Check the result in the official app and allow time for the next poll. If the boiler reports no usable thermostat ID or multiple distinct thermostat IDs, the integration raises an error before sending a command.

### MiGo accounts

When the configured client ID is the MiGo one (user prefix `sdbg`), the
integration also reads the MiGo settings and status data and adds these
read-only entities:

| Platform | Added entities |
| --- | --- |
| Sensor | Heating power request (0–100 %), room temperature/humidity, boiler mode, water pressure, WiFi/RF signal, firmware, battery state |
| Binary sensor | Boiler, eBus, maintenance, water-pressure and internal errors, boiler status, reachability, Away, scheduled hot water |

They are added only when the MiGo endpoints return data. vSMART accounts keep
the behaviour described above. See [docs/MIGO.md](docs/MIGO.md) for the API
calls and how the data is merged.

### Manual setpoint end time

Starting with version `0.2.2`, the climate entity exposes `setpoint_end_time`
as an ISO 8601 timestamp in UTC when the Vaillant cloud reports the end of a
manual temperature override. You can use it in a dashboard and convert it to
local time. The attribute is `None` when the thermostat follows its schedule
or when the cloud does not provide a usable deadline.

## Installation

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
- [MiGo support](docs/MIGO.md)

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
