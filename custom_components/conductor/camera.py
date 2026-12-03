"""Screenshot of the PC's main monitor as a camera."""

from __future__ import annotations

import base64
import logging
import time
from typing import Any

from homeassistant.components.camera import Camera
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import ConductorError
from .const import CONF_SCREENSHOT_WIDTH, DEFAULT_SCREENSHOT_WIDTH
from .coordinator import ConductorConfigEntry, ConductorCoordinator
from .entity import ConductorEntity

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 1
# Several cards showing the same camera share one screenshot.
CACHE_SECONDS = 4


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConductorConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([ConductorScreenCamera(entry.runtime_data)])


class ConductorScreenCamera(ConductorEntity, Camera):
    """Fetches a screenshot from the helper in the active session on demand."""

    _attr_content_type = "image/jpeg"
    _attr_frame_interval = 10

    def __init__(self, coordinator: ConductorCoordinator) -> None:
        ConductorEntity.__init__(self, coordinator, "screen")
        Camera.__init__(self)
        self._image: bytes | None = None
        self._image_time = 0.0
        self._info: dict[str, Any] = {}
        self._error: str | None = None

    @property
    def available(self) -> bool:
        data = self.coordinator.data or {}
        return self.coordinator.online and bool((data.get("features") or {}).get("screenshots", True))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        sessions = (self.coordinator.data or {}).get("sessions") or []
        return {
            "user": self._info.get("user"),
            "taken": self._info.get("time"),
            "error": self._error,
            "screen_available": any(s.get("screen") and s.get("state") == "active" for s in sessions),
        }

    async def async_camera_image(self, width: int | None = None, height: int | None = None) -> bytes | None:
        if not self.coordinator.online:
            return None
        if self._image is not None and time.monotonic() - self._image_time < CACHE_SECONDS:
            return self._image
        max_width = int(self.coordinator.config_entry.options.get(CONF_SCREENSHOT_WIDTH, DEFAULT_SCREENSHOT_WIDTH))
        if width:
            max_width = min(max_width, max(160, int(width)))
        try:
            result = await self.coordinator.client.screenshot(max_width=max_width)
        except ConductorError as err:
            # e.g. no user logged on, workstation locked, screenshots disabled on the PC
            code = getattr(err, "code", None) or str(err)
            if code != self._error:
                _LOGGER.debug("No screenshot from %s: %s", self.coordinator.config_entry.title, err)
            self._error = code
            self._image = None
            self.async_write_ha_state()
            return None
        self._image = base64.b64decode(result.get("data") or "")
        self._image_time = time.monotonic()
        self._info = result
        if self._error is not None:
            self._error = None
            self.async_write_ha_state()
        return self._image
