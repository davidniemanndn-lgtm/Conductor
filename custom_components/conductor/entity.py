"""Base entity and helpers that read the status document."""

from __future__ import annotations

from typing import Any

from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo, format_mac
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER
from .coordinator import ConductorCoordinator


class ConductorEntity(CoordinatorEntity[ConductorCoordinator]):
    """Entity that belongs to one PC."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: ConductorCoordinator, key: str) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.unique_id}_{key}"
        self._attr_translation_key = key
        data = coordinator.data or {}
        os_info = data.get("os") or {}
        agent = data.get("agent") or {}
        connections = set()
        if coordinator.mac:
            connections.add((CONNECTION_NETWORK_MAC, format_mac(coordinator.mac)))
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, str(entry.unique_id))},
            connections=connections,
            name=entry.title,
            manufacturer=MANUFACTURER,
            model=os_info.get("name") or "Windows PC",
            sw_version=agent.get("version"),
            hw_version=os_info.get("build"),
        )

    @property
    def data(self) -> dict[str, Any]:
        return self.coordinator.data or {}


def interactive_sessions(data: dict[str, Any]) -> list[dict[str, Any]]:
    return list(data.get("sessions") or [])


def active_session(data: dict[str, Any]) -> dict[str, Any] | None:
    """The session that sits at the screen: active console first, then any active one."""
    sessions = [s for s in interactive_sessions(data) if s.get("state") == "active"]
    for s in sessions:
        if not s.get("remote"):
            return s
    return sessions[0] if sessions else None


def waiting_windows(data: dict[str, Any]) -> list[dict[str, Any]]:
    return [w for w in data.get("windows") or [] if w.get("waiting") or w.get("hung")]


def running_watched(data: dict[str, Any], watched: list[str]) -> list[dict[str, Any]]:
    """Watched programs that run, with their windows."""
    result = []
    for name in watched:
        procs = [p for p in data.get("processes") or [] if str(p.get("name", "")).lower() == name]
        if not procs:
            continue
        windows = [
            w.get("title")
            for w in data.get("windows") or []
            if str(w.get("process", "")).lower() == name and w.get("title")
        ]
        result.append(
            {
                "name": procs[0].get("name"),
                "instances": sum(int(p.get("count") or 1) for p in procs),
                "sessions": sorted({p.get("session") for p in procs}),
                "windows": windows,
            }
        )
    return result


def window_summary(window: dict[str, Any]) -> dict[str, Any]:
    keys = ("process", "title", "user", "session", "dialog", "waiting", "hung", "text", "buttons")
    out = {k: window[k] for k in keys if k in window and window[k] not in (None, "", [])}
    if "buttons" in out:
        out["buttons"] = [b.get("text") for b in out["buttons"] if isinstance(b, dict)]
    return out
