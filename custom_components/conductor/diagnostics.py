"""Diagnostics for Conductor."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import CONF_KEY
from .coordinator import ConductorConfigEntry

TO_REDACT = {CONF_KEY, "machine_id", "user", "domain", "title", "text", "mac", "hostname"}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ConductorConfigEntry) -> dict[str, Any]:
    coordinator = entry.runtime_data
    return {
        "entry": async_redact_data({"data": dict(entry.data), "options": dict(entry.options)}, TO_REDACT),
        "online": coordinator.online,
        "status": async_redact_data(coordinator.data or {}, TO_REDACT),
    }
