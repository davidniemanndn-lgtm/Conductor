"""Binary sensors for Conductor."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import ConductorConfigEntry, ConductorCoordinator
from .entity import (
    ConductorEntity,
    active_session,
    interactive_sessions,
    running_watched,
    waiting_windows,
    window_summary,
)

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class ConductorBinarySensorDescription(BinarySensorEntityDescription):
    is_on_fn: Callable[[dict[str, Any], ConductorCoordinator], bool]
    attrs_fn: Callable[[dict[str, Any], ConductorCoordinator], dict[str, Any]] | None = None


def _sessions_attrs(data: dict[str, Any], _: ConductorCoordinator) -> dict[str, Any]:
    return {
        "users": [
            {
                "user": s.get("user"),
                "state": s.get("state"),
                "remote": s.get("remote"),
                "locked": s.get("locked"),
            }
            for s in interactive_sessions(data)
        ]
    }


def _waiting_attrs(data: dict[str, Any], _: ConductorCoordinator) -> dict[str, Any]:
    return {"windows": [window_summary(w) for w in waiting_windows(data)]}


def _programs_attrs(data: dict[str, Any], coordinator: ConductorCoordinator) -> dict[str, Any]:
    return {
        "watched": coordinator.watched_programs,
        "running": running_watched(data, coordinator.watched_programs),
    }


def _shutdown_attrs(data: dict[str, Any], _: ConductorCoordinator) -> dict[str, Any]:
    sd = data.get("shutdown") or {}
    return {"action": sd.get("action"), "at": sd.get("at"), "force": sd.get("force")}


BINARY_SENSORS: tuple[ConductorBinarySensorDescription, ...] = (
    ConductorBinarySensorDescription(
        key="user_logged_in",
        device_class=BinarySensorDeviceClass.OCCUPANCY,
        is_on_fn=lambda d, _: active_session(d) is not None,
        attrs_fn=_sessions_attrs,
    ),
    ConductorBinarySensorDescription(
        key="waiting_for_input",
        device_class=BinarySensorDeviceClass.PROBLEM,
        is_on_fn=lambda d, _: bool(waiting_windows(d)),
        attrs_fn=_waiting_attrs,
    ),
    ConductorBinarySensorDescription(
        key="shutdown_pending",
        is_on_fn=lambda d, _: bool((d.get("shutdown") or {}).get("pending")),
        attrs_fn=_shutdown_attrs,
    ),
    ConductorBinarySensorDescription(
        key="remote_desktop_session",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        is_on_fn=lambda d, _: int((d.get("rdp") or {}).get("active_sessions") or 0) > 0,
    ),
    ConductorBinarySensorDescription(
        key="disk_health",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        is_on_fn=lambda d, _: any(
            disk.get("health") in ("warning", "unhealthy")
            for disk in (d.get("hardware") or {}).get("physical_disks") or []
        ),
        attrs_fn=lambda d, _: {
            "disks": {
                str(disk.get("model")): disk.get("health")
                for disk in (d.get("hardware") or {}).get("physical_disks") or []
            }
        },
    ),
    ConductorBinarySensorDescription(
        key="remote_desktop_enabled",
        entity_category=EntityCategory.DIAGNOSTIC,
        is_on_fn=lambda d, _: bool((d.get("rdp") or {}).get("enabled")),
    ),
)

WATCHED_PROGRAMS = ConductorBinarySensorDescription(
    key="watched_programs_running",
    device_class=BinarySensorDeviceClass.RUNNING,
    is_on_fn=lambda d, c: bool(running_watched(d, c.watched_programs)),
    attrs_fn=_programs_attrs,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConductorConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    entities: list[BinarySensorEntity] = [ConductorOnlineSensor(coordinator)]
    entities.extend(ConductorBinarySensor(coordinator, d) for d in BINARY_SENSORS)
    if coordinator.watched_programs:
        entities.append(ConductorBinarySensor(coordinator, WATCHED_PROGRAMS))
    async_add_entities(entities)


class ConductorBinarySensor(ConductorEntity, BinarySensorEntity):
    entity_description: ConductorBinarySensorDescription

    def __init__(self, coordinator: ConductorCoordinator, description: ConductorBinarySensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool:
        return self.entity_description.is_on_fn(self.data, self.coordinator)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(self.data, self.coordinator)


class ConductorOnlineSensor(ConductorEntity, BinarySensorEntity):
    """On while the agent answers. Stays available when the PC is off."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    def __init__(self, coordinator: ConductorCoordinator) -> None:
        super().__init__(coordinator, "online")

    @property
    def available(self) -> bool:
        return True

    @property
    def is_on(self) -> bool:
        return self.coordinator.online
