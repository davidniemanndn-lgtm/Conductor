"""Serves the Conductor Lovelace card."""

from __future__ import annotations

import logging
from pathlib import Path

from homeassistant.core import HomeAssistant

from ..const import DOMAIN, VERSION

_LOGGER = logging.getLogger(__name__)

CARD_FILE = "conductor-card.js"
URL_BASE = f"/{DOMAIN}_static"


async def async_register_card(hass: HomeAssistant) -> None:
    """Serve the card and load it in every browser (no manual resource needed)."""
    if getattr(hass, "http", None) is None:
        return  # tests or setups without the web server
    from homeassistant.components.frontend import add_extra_js_url  # noqa: PLC0415
    from homeassistant.components.http import StaticPathConfig  # noqa: PLC0415

    directory = Path(__file__).parent
    try:
        await hass.http.async_register_static_paths([StaticPathConfig(URL_BASE, str(directory), True)])
    except RuntimeError:
        pass  # already registered (integration reloaded)
    try:
        add_extra_js_url(hass, f"{URL_BASE}/{CARD_FILE}?v={VERSION}")
    except KeyError:
        _LOGGER.debug("Frontend not loaded; card not registered")
