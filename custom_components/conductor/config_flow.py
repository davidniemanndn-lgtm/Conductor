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
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import ConductorAuthError, ConductorClient, ConductorConnectionError, ConductorError
from .const import (
    CONF_BROADCAST,
    CONF_FORCE,
    CONF_KEY,
    CONF_SHUTDOWN_DELAY,
    CONF_SHUTDOWN_MESSAGE,
    CONF_WATCHED_PROGRAMS,
    DEFAULT_BROADCAST,
    DEFAULT_PORT,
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


class ConductorOptionsFlow(OptionsFlow):
    """Watched programs and shutdown defaults."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            data = dict(user_input)
            data[CONF_WATCHED_PROGRAMS] = ", ".join(parse_program_list(data.get(CONF_WATCHED_PROGRAMS, "")))
            data[CONF_SHUTDOWN_DELAY] = int(data.get(CONF_SHUTDOWN_DELAY, DEFAULT_SHUTDOWN_DELAY))
            return self.async_create_entry(data=data)

        o = self.config_entry.options
        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_WATCHED_PROGRAMS,
                    description={"suggested_value": o.get(CONF_WATCHED_PROGRAMS, "")},
                ): TextSelector(TextSelectorConfig(multiline=True)),
                vol.Required(
                    CONF_SHUTDOWN_DELAY, default=o.get(CONF_SHUTDOWN_DELAY, DEFAULT_SHUTDOWN_DELAY)
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=0, max=MAX_SHUTDOWN_DELAY, step=1, unit_of_measurement="s", mode=NumberSelectorMode.BOX
                    )
                ),
                vol.Optional(
                    CONF_SHUTDOWN_MESSAGE,
                    description={"suggested_value": o.get(CONF_SHUTDOWN_MESSAGE, "")},
                ): str,
                vol.Required(CONF_FORCE, default=o.get(CONF_FORCE, False)): BooleanSelector(),
                vol.Required(CONF_BROADCAST, default=o.get(CONF_BROADCAST, DEFAULT_BROADCAST)): str,
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
