"""The Vaillant vSMART climate platform."""
from __future__ import annotations

import logging

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from vaillant_netatmo_api_ng import ApiException, RequestUnauthorizedException

from .const import DOMAIN
from .entity import (
    VaillantCoordinator,
    VaillantModuleSettingsEntity,
    VaillantProgramEntity,
    VaillantSettingsEntity,
)
from .home_targeting import target_home
from .migo_features import (
    DHW_CONTROL_OPTIONS,
    HEATING_ALGORITHM_OPTIONS,
    HEATING_TYPE_OPTIONS,
    read_heating_type,
)

_LOGGER: logging.Logger = logging.getLogger(__package__)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_devices: AddEntitiesCallback
):
    """Set up Vaillant vSMART from a config entry."""

    coordinator: VaillantCoordinator = hass.data[DOMAIN][entry.entry_id]

    new_devices = [
        VaillantScheduleSelect(coordinator, device.id, module.id, program_id=program.id)
        for device in coordinator.data.devices.values()
        for module in device.modules
        for program in module.therm_program_list
    ]
    if coordinator.data.module_configs or coordinator.data.home_configs:
        new_devices.extend(
            VaillantHeatingTypeSelect(coordinator, device.id)
            for device in coordinator.data.devices.values()
        )
        new_devices.extend(
            VaillantHeatingAlgorithmSelect(coordinator, device.id)
            for device in coordinator.data.devices.values()
        )
        new_devices.extend(
            VaillantDhwControlSelect(coordinator, device.id)
            for device in coordinator.data.devices.values()
        )
        for device in coordinator.data.devices.values():
            home = target_home(
                coordinator.data.homes.values(),
                [module.id for module in device.modules],
            )
            if home is None:
                continue
            schedules = coordinator.data.home_settings.get(home.id, {}).get(
                "schedules", []
            )
            if any(
                isinstance(schedule, dict) and schedule.get("type") == "therm"
                for schedule in schedules
            ):
                new_devices.append(
                    VaillantActiveScheduleSelect(coordinator, device.id)
                )
        for device in coordinator.data.devices.values():
            for module in device.modules:
                if getattr(module, "type", None) != "NAThermVaillant":
                    continue
                if isinstance(
                    coordinator.data.module_configs.get(module.id, {}).get(
                        "behavior"
                    ),
                    int,
                ):
                    new_devices.append(
                        VaillantRelayPolaritySelect(
                            coordinator, device.id, module.id
                        )
                    )
    async_add_devices(new_devices)


class VaillantScheduleSelect(VaillantProgramEntity, SelectEntity):
    """Vaillant vSMART Select."""

    @property
    def name(self) -> str:
        """Return the name of the select."""

        return self._program.name

    @property
    def entity_category(self) -> EntityCategory:
        """Return entity category for this select."""

        return EntityCategory.DIAGNOSTIC

    @property
    def current_option(self) -> str | None:
        """Currently active profile in a schedule."""

        zone = self._program.get_active_zone()

        if zone:
            return zone.name

        return None

    @property
    def options(self) -> list[str]:
        """All profiles available in the schedule."""

        return [zone.name for zone in self._program.zones]

    async def async_select_option(self, option: str) -> None:
        """Select different active profile."""

        _LOGGER.info(
            "Active profile can't be changed, it is always tracking a schedule. To change the profile, edit a schedule."
        )


class VaillantHeatingTypeSelect(VaillantSettingsEntity, SelectEntity):
    """MiGo heating type (radiators, underfloor heating or unknown)."""

    _settings_unique_id_suffix = "heating_type"

    @property
    def translation_key(self) -> str:
        """Return the translation key."""

        return "heating_type"

    @property
    def entity_category(self) -> EntityCategory:
        """Return the entity category."""

        return EntityCategory.CONFIG

    @property
    def options(self) -> list[str]:
        """Return the supported heating types."""

        return list(HEATING_TYPE_OPTIONS)

    @property
    def current_option(self) -> str | None:
        """Return the configured heating type."""

        value = read_heating_type(self._home_settings, self._module_config)
        if value is not None:
            return value
        if self._home_settings or self._module_config:
            # The settings web app shows "unknown" when the field is absent.
            return "unknown"
        return None

    async def async_select_option(self, option: str) -> None:
        """Change the heating type."""

        if option not in HEATING_TYPE_OPTIONS:
            raise ValueError(f"Unsupported heating type: {option}")
        try:
            await self._client.async_set_heating_type(self._device_id, option)
        except RequestUnauthorizedException:
            raise
        except ApiException as ex:
            _LOGGER.exception("Unable to update heating type: %s", ex)
            raise HomeAssistantError("Unable to update heating type") from ex

        await self.coordinator.async_request_refresh()


class VaillantHeatingAlgorithmSelect(VaillantSettingsEntity, SelectEntity):
    """MiGo heating algorithm (hysteresis or PID)."""

    _settings_unique_id_suffix = "heating_algorithm"

    @property
    def translation_key(self) -> str:
        """Return the translation key."""

        return "heating_algorithm"

    @property
    def entity_category(self) -> EntityCategory:
        """Return the entity category."""

        return EntityCategory.CONFIG

    @property
    def options(self) -> list[str]:
        """Return the supported algorithms."""

        return list(HEATING_ALGORITHM_OPTIONS)

    @property
    def current_option(self) -> str | None:
        """Return the active heating algorithm."""

        value = self._module_config.get("therm_heating_algorithm")
        if isinstance(value, str) and value:
            return value
        if self._module_config:
            # The settings web app defaults to the simple algorithm.
            return "simple_algo"
        return None

    async def async_select_option(self, option: str) -> None:
        """Change the heating algorithm."""

        if option not in HEATING_ALGORITHM_OPTIONS:
            raise ValueError(f"Unsupported heating algorithm: {option}")
        try:
            await self._client.async_set_heating_algorithm(self._device_id, option)
        except RequestUnauthorizedException:
            raise
        except ApiException as ex:
            _LOGGER.exception("Unable to update heating algorithm: %s", ex)
            raise HomeAssistantError("Unable to update heating algorithm") from ex

        await self.coordinator.async_request_refresh()


class VaillantDhwControlSelect(VaillantSettingsEntity, SelectEntity):
    """MiGo DHW storage mode."""

    _settings_unique_id_suffix = "dhw_control"

    @property
    def translation_key(self) -> str:
        """Return the translation key."""

        return "dhw_control"

    @property
    def entity_category(self) -> EntityCategory:
        """Return the entity category."""

        return EntityCategory.CONFIG

    @property
    def options(self) -> list[str]:
        """Return the supported DHW storage modes."""

        return list(DHW_CONTROL_OPTIONS)

    @property
    def current_option(self) -> str | None:
        """Return the configured DHW storage mode."""

        for source in (
            self._module_config,
            self._home_config,
            self._home_settings,
        ):
            value = source.get("dhw_control")
            if isinstance(value, str) and value in DHW_CONTROL_OPTIONS:
                return value
        return None

    async def async_select_option(self, option: str) -> None:
        """Change the DHW storage mode."""

        if option not in DHW_CONTROL_OPTIONS:
            raise ValueError(f"Unsupported DHW control: {option}")
        try:
            await self._client.async_set_dhw_control(
                self._home.id, self._device_id, option
            )
        except RequestUnauthorizedException:
            raise
        except ApiException as ex:
            _LOGGER.exception("Unable to update DHW storage mode: %s", ex)
            raise HomeAssistantError("Unable to update DHW storage mode") from ex

        await self.coordinator.async_request_refresh()


class VaillantActiveScheduleSelect(VaillantSettingsEntity, SelectEntity):
    """MiGo active heating schedule (homesdata schedules[])."""

    _settings_unique_id_suffix = "active_schedule"

    @property
    def translation_key(self) -> str:
        """Return the translation key."""

        return "active_schedule"

    @property
    def _heating_schedules(self) -> list[dict]:
        """Return the home's therm-type schedules."""

        return [
            schedule
            for schedule in self._home_settings.get("schedules", [])
            if isinstance(schedule, dict) and schedule.get("type") == "therm"
        ]

    @staticmethod
    def _schedule_name(schedule: dict) -> str:
        """Return a display name for a schedule."""

        return str(schedule.get("name") or f"Schedule {schedule.get('id')}")

    @property
    def options(self) -> list[str]:
        """Return the available heating schedule names."""

        return [self._schedule_name(schedule) for schedule in self._heating_schedules]

    @property
    def current_option(self) -> str | None:
        """Return the selected heating schedule name."""

        for schedule in self._heating_schedules:
            if schedule.get("selected"):
                return self._schedule_name(schedule)
        return None

    async def async_select_option(self, option: str) -> None:
        """Activate a different heating schedule."""

        schedule_id = next(
            (
                schedule.get("id")
                for schedule in self._heating_schedules
                if self._schedule_name(schedule) == option
            ),
            None,
        )
        if not schedule_id:
            raise HomeAssistantError(f"Schedule not found: {option}")

        try:
            await self._client.async_switch_home_schedule(
                self._home.id, schedule_id
            )
        except RequestUnauthorizedException:
            raise
        except ApiException as ex:
            _LOGGER.exception("Unable to switch schedule: %s", ex)
            raise HomeAssistantError("Unable to switch schedule") from ex

        await self.coordinator.async_request_refresh()


class VaillantRelayPolaritySelect(
    VaillantModuleSettingsEntity, SelectEntity
):
    """MiGo thermostat relay polarity (normal or inverted)."""

    _settings_unique_id_suffix = "relay_polarity"

    @property
    def translation_key(self) -> str:
        """Return the translation key."""

        return "relay_polarity"

    @property
    def entity_category(self) -> EntityCategory:
        """Return the entity category."""

        return EntityCategory.CONFIG

    @property
    def options(self) -> list[str]:
        """Return the possible polarities."""

        return ["normal", "inverted"]

    @property
    def current_option(self) -> str | None:
        """Return the configured polarity."""

        behavior = self._module_config.get("behavior")
        if not isinstance(behavior, int) or isinstance(behavior, bool):
            return None
        return "inverted" if behavior & 64 else "normal"

    async def async_select_option(self, option: str) -> None:
        """Change the relay polarity."""

        if option not in ("normal", "inverted"):
            raise ValueError(f"Unsupported polarity: {option}")
        try:
            await self._client.async_set_relay_polarity(
                self._module_id, option == "inverted"
            )
        except RequestUnauthorizedException:
            raise
        except ApiException as ex:
            _LOGGER.exception("Unable to update relay polarity: %s", ex)
            raise HomeAssistantError("Unable to update relay polarity") from ex

        await self.coordinator.async_request_refresh()
