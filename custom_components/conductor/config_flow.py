"""Config flow for Conductor."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.data_entry_flow import section
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import ConductorAuthError, ConductorClient, ConductorConnectionError, ConductorError
from .const import (
    AUTO_OFF_AFTER_SHUTDOWN,
    AUTO_OFF_ALWAYS,
    AUTO_OFF_NEVER,
    CONF_AUTO_OFF,
    CONF_BROADCAST,
    CONF_FORCE,
    CONF_KEY,
    CONF_MAX_WAIT,
    CONF_MIN_OFF_TIME,
    CONF_PLUG,
    CONF_POWER_HOLD,
    CONF_POWER_SENSOR,
    CONF_POWER_THRESHOLD,
    CONF_SCREENSHOT_WIDTH,
    CONF_SHUTDOWN_DELAY,
    CONF_SHUTDOWN_MESSAGE,
    CONF_WAIT_FOR_PROGRAMS,
    CONF_WATCHED_PROGRAMS,
    DEFAULT_AUTO_OFF,
    DEFAULT_BROADCAST,
    DEFAULT_MIN_OFF_TIME,
    DEFAULT_PORT,
    DEFAULT_POWER_HOLD,
    DEFAULT_POWER_THRESHOLD,
    DEFAULT_SCREENSHOT_WIDTH,
    DEFAULT_SHUTDOWN_DELAY,
    DOMAIN,
    MAX_SHUTDOWN_DELAY,
)
from .coordinator import parse_program_list

_LOGGER = logging.getLogger(__name__)

PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
PORT = NumberSelector(NumberSelectorConfig(min=1, max=65535, mode=NumberSelectorMode.BOX))


def _user_schema(defaults: Mapping[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_HOST, default=defaults.get(CONF_HOST, "")): str,
            vol.Required(CONF_PORT, default=defaults.get(CONF_PORT, DEFAULT_PORT)): PORT,
            vol.Required(CONF_KEY): PASSWORD,
        }
    )


async def _validate(hass: HomeAssistant, host: str, port: int, key: str) -> tuple[dict[str, Any], dict[str, str]]:
    """Return (status, errors)."""
    client = ConductorClient(async_get_clientsession(hass), host, port, key)
    try:
        return await client.status(), {}
    except ConductorAuthError as err:
        return {}, {"base": "clock_skew" if err.code == "clock_skew" else "invalid_auth"}
    except ConductorConnectionError:
        return {}, {"base": "cannot_connect"}
    except ConductorError:
        _LOGGER.exception("Unexpected answer from Conductor Agent")
        return {}, {"base": "unknown"}


class ConductorConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add a PC."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            port = int(user_input[CONF_PORT])
            key = user_input[CONF_KEY].strip()
            status, errors = await _validate(self.hass, host, port, key)
            if not errors:
                agent = status.get("agent") or {}
                await self.async_set_unique_id(agent.get("machine_id") or host.lower())
                self._abort_if_unique_id_configured(updates={CONF_HOST: host, CONF_PORT: port, CONF_KEY: key})
                return self.async_create_entry(
                    title=agent.get("hostname") or host,
                    data={CONF_HOST: host, CONF_PORT: port, CONF_KEY: key},
                )
        return self.async_show_form(
            step_id="user",
            data_schema=_user_schema(user_input or {}),
            errors=errors,
        )

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            port = int(user_input[CONF_PORT])
            key = user_input[CONF_KEY].strip()
            status, errors = await _validate(self.hass, host, port, key)
            if not errors:
                machine_id = (status.get("agent") or {}).get("machine_id")
                if machine_id:
                    await self.async_set_unique_id(machine_id)
                    self._abort_if_unique_id_mismatch(reason="wrong_device")
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_HOST: host, CONF_PORT: port, CONF_KEY: key}
                )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=_user_schema(user_input or entry.data),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            key = user_input[CONF_KEY].strip()
            _, errors = await _validate(self.hass, entry.data[CONF_HOST], entry.data[CONF_PORT], key)
            if not errors:
                return self.async_update_reload_and_abort(entry, data_updates={CONF_KEY: key})
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_KEY): PASSWORD}),
            description_placeholders={"name": entry.title},
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: Any) -> ConductorOptionsFlow:
        return ConductorOptionsFlow()


SECTION_SHUTDOWN = "shutdown"
SECTION_SCREEN = "screen"
SECTION_PLUG = "power_plug"

SECTIONS: dict[str, tuple[str, ...]] = {
    SECTION_SHUTDOWN: (
        CONF_WATCHED_PROGRAMS,
        CONF_WAIT_FOR_PROGRAMS,
        CONF_MAX_WAIT,
        CONF_SHUTDOWN_DELAY,
        CONF_SHUTDOWN_MESSAGE,
        CONF_FORCE,
    ),
    SECTION_SCREEN: (CONF_SCREENSHOT_WIDTH,),
    SECTION_PLUG: (
        CONF_PLUG,
        CONF_POWER_SENSOR,
        CONF_POWER_THRESHOLD,
        CONF_POWER_HOLD,
        CONF_MIN_OFF_TIME,
        CONF_AUTO_OFF,
        CONF_BROADCAST,
    ),
}


def _seconds(maximum: int, unit: str = "s", step: float = 1) -> NumberSelector:
    return NumberSelector(
        NumberSelectorConfig(min=0, max=maximum, step=step, unit_of_measurement=unit, mode=NumberSelectorMode.BOX)
    )


def _suggested(options: Mapping[str, Any], key: str, default: Any = None) -> dict[str, Any]:
    value = options.get(key, default)
    return {"suggested_value": value} if value not in (None, "") else {}


def _options_schema(o: Mapping[str, Any]) -> vol.Schema:
    shutdown = vol.Schema(
        {
            vol.Optional(CONF_WATCHED_PROGRAMS, description=_suggested(o, CONF_WATCHED_PROGRAMS)): TextSelector(
                TextSelectorConfig(multiline=True)
            ),
            vol.Required(CONF_WAIT_FOR_PROGRAMS, default=o.get(CONF_WAIT_FOR_PROGRAMS, True)): BooleanSelector(),
            vol.Required(CONF_MAX_WAIT, default=o.get(CONF_MAX_WAIT, 0)): _seconds(7 * 24 * 60, "min"),
            vol.Required(CONF_SHUTDOWN_DELAY, default=o.get(CONF_SHUTDOWN_DELAY, DEFAULT_SHUTDOWN_DELAY)): _seconds(
                MAX_SHUTDOWN_DELAY
            ),
            vol.Optional(CONF_SHUTDOWN_MESSAGE, description=_suggested(o, CONF_SHUTDOWN_MESSAGE)): str,
            vol.Required(CONF_FORCE, default=o.get(CONF_FORCE, False)): BooleanSelector(),
        }
    )
    screen = vol.Schema(
        {
            vol.Required(CONF_SCREENSHOT_WIDTH, default=o.get(CONF_SCREENSHOT_WIDTH, DEFAULT_SCREENSHOT_WIDTH)): (
                NumberSelector(
                    NumberSelectorConfig(min=320, max=3840, step=16, unit_of_measurement="px", mode=NumberSelectorMode.BOX)
                )
            ),
        }
    )
    plug = vol.Schema(
        {
            vol.Optional(CONF_PLUG, description=_suggested(o, CONF_PLUG)): EntitySelector(
                EntitySelectorConfig(domain="switch")
            ),
            vol.Optional(CONF_POWER_SENSOR, description=_suggested(o, CONF_POWER_SENSOR)): EntitySelector(
                EntitySelectorConfig(domain="sensor", device_class="power")
            ),
            vol.Required(CONF_POWER_THRESHOLD, default=o.get(CONF_POWER_THRESHOLD, DEFAULT_POWER_THRESHOLD)): (
                _seconds(500, "W", 0.5)
            ),
            vol.Required(CONF_POWER_HOLD, default=o.get(CONF_POWER_HOLD, DEFAULT_POWER_HOLD)): _seconds(3600),
            vol.Required(CONF_MIN_OFF_TIME, default=o.get(CONF_MIN_OFF_TIME, DEFAULT_MIN_OFF_TIME)): _seconds(3600),
            vol.Required(CONF_AUTO_OFF, default=o.get(CONF_AUTO_OFF, DEFAULT_AUTO_OFF)): SelectSelector(
                SelectSelectorConfig(
                    options=[AUTO_OFF_AFTER_SHUTDOWN, AUTO_OFF_ALWAYS, AUTO_OFF_NEVER],
                    translation_key=CONF_AUTO_OFF,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(CONF_BROADCAST, default=o.get(CONF_BROADCAST, DEFAULT_BROADCAST)): str,
        }
    )
    return vol.Schema(
        {
            vol.Required(SECTION_SHUTDOWN): section(shutdown, {"collapsed": False}),
            vol.Required(SECTION_SCREEN): section(screen, {"collapsed": True}),
            vol.Required(SECTION_PLUG): section(plug, {"collapsed": not o.get(CONF_PLUG)}),
        }
    )


class ConductorOptionsFlow(OptionsFlow):
    """Shutdown behaviour, screenshot size and the power plug."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            data: dict[str, Any] = {}
            for name in SECTIONS:
                data.update(user_input.get(name) or {})
            data[CONF_WATCHED_PROGRAMS] = ", ".join(parse_program_list(data.get(CONF_WATCHED_PROGRAMS, "")))
            for key in (CONF_SHUTDOWN_DELAY, CONF_MAX_WAIT, CONF_SCREENSHOT_WIDTH, CONF_POWER_HOLD, CONF_MIN_OFF_TIME):
                if key in data:
                    data[key] = int(data[key])
            if data.get(CONF_PLUG) and not data.get(CONF_POWER_SENSOR) and data.get(CONF_AUTO_OFF) != AUTO_OFF_NEVER:
                errors["base"] = "power_sensor_required"
            else:
                return self.async_create_entry(data=data)

        return self.async_show_form(
            step_id="init",
            data_schema=_options_schema(self.config_entry.options),
            errors=errors,
        )
