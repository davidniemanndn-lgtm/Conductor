"""Conductor: monitor and control Windows PCs from Home Assistant."""

from __future__ import annotations

import voluptuous as vol

from homeassistant.const import CONF_DEVICE_ID, CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import ConductorClient, ConductorError
from .const import (
    ATTR_ACTION,
    ATTR_DELAY,
    ATTR_MESSAGE,
    CONF_FORCE,
    CONF_KEY,
    CONF_MAX_WAIT,
    CONF_SHUTDOWN_DELAY,
    CONF_SHUTDOWN_MESSAGE,
    CONF_WAIT_FOR_PROGRAMS,
    DEFAULT_SHUTDOWN_DELAY,
    DOMAIN,
    MAX_SHUTDOWN_DELAY,
    SERVICE_POWER,
)
from .coordinator import ConductorConfigEntry, ConductorCoordinator
from .frontend import async_register_card
from .power import PowerManager

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.BUTTON, Platform.CAMERA, Platform.SENSOR]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

POWER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_DEVICE_ID): vol.All(cv.ensure_list, [cv.string]),
        vol.Required(ATTR_ACTION): vol.In(["shutdown", "restart", "abort"]),
        vol.Optional(ATTR_DELAY): vol.All(vol.Coerce(int), vol.Range(min=0, max=MAX_SHUTDOWN_DELAY)),
        vol.Optional(ATTR_MESSAGE): cv.string,
        vol.Optional(CONF_FORCE): cv.boolean,
    }
)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the power service."""

    async def handle_power(call: ServiceCall) -> None:
        registry = dr.async_get(hass)
        for device_id in call.data[CONF_DEVICE_ID]:
            device = registry.async_get(device_id)
            entry = None
            if device:
                for entry_id in device.config_entries:
                    candidate = hass.config_entries.async_get_entry(entry_id)
                    if candidate and candidate.domain == DOMAIN:
                        entry = candidate
                        break
            if entry is None or not hasattr(entry, "runtime_data"):
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="unknown_device",
                    translation_placeholders={"device_id": device_id},
                )
            await async_power(
                entry.runtime_data,
                call.data[ATTR_ACTION],
                call.data.get(ATTR_DELAY),
                call.data.get(ATTR_MESSAGE),
                call.data.get(CONF_FORCE),
            )

    hass.services.async_register(DOMAIN, SERVICE_POWER, handle_power, schema=POWER_SCHEMA)
    await async_register_card(hass)
    return True


async def async_power(
    coordinator: ConductorCoordinator,
    action: str,
    delay: int | None = None,
    message: str | None = None,
    force: bool | None = None,
) -> None:
    """Send a power command, filling in the defaults from the options."""
    options = coordinator.config_entry.options
    if delay is None:
        delay = int(options.get(CONF_SHUTDOWN_DELAY, DEFAULT_SHUTDOWN_DELAY))
    if message is None:
        message = options.get(CONF_SHUTDOWN_MESSAGE) or None
    if force is None:
        force = bool(options.get(CONF_FORCE, False))
    wait_for: list[str] = []
    max_wait = 0
    if action in ("shutdown", "restart") and options.get(CONF_WAIT_FOR_PROGRAMS, True):
        wait_for = coordinator.watched_programs
        max_wait = int(options.get(CONF_MAX_WAIT, 0)) * 60
    try:
        await coordinator.client.power(
            action, delay=delay, message=message, force=force, wait_for=wait_for, max_wait=max_wait
        )
    except ConductorError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="command_failed",
            translation_placeholders={"error": str(err)},
        ) from err
    if coordinator.power_manager is not None:
        if action == "shutdown":
            coordinator.power_manager.shutdown_requested()
        elif action == "abort":
            coordinator.power_manager.shutdown_aborted()
    await coordinator.async_request_refresh()


async def async_setup_entry(hass: HomeAssistant, entry: ConductorConfigEntry) -> bool:
    client = ConductorClient(
        async_get_clientsession(hass),
        entry.data[CONF_HOST],
        entry.data[CONF_PORT],
        entry.data[CONF_KEY],
    )
    coordinator = ConductorCoordinator(hass, entry, client)
    # A switched-off PC is normal: do not fail setup, entities show it as offline.
    await coordinator.async_refresh()
    if isinstance(coordinator.last_exception, ConfigEntryAuthFailed):
        raise coordinator.last_exception
    entry.runtime_data = coordinator
    coordinator.power_manager = PowerManager(hass, coordinator)
    await coordinator.power_manager.async_setup()
    entry.async_on_unload(coordinator.power_manager.async_unload)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    options = dict(entry.options)

    async def _async_entry_updated(hass: HomeAssistant, entry: ConductorConfigEntry) -> None:
        # Reload only when the options changed, not when the learned MAC address is stored.
        if dict(entry.options) != options:
            await hass.config_entries.async_reload(entry.entry_id)

    entry.async_on_unload(entry.add_update_listener(_async_entry_updated))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConductorConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
