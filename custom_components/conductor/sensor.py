"""Sensors for Conductor."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .coordinator import ConductorConfigEntry, ConductorCoordinator
from .entity import ConductorEntity, active_session, interactive_sessions, window_summary

PARALLEL_UPDATES = 0

MAX_WINDOWS_IN_ATTRIBUTES = 50


@dataclass(frozen=True, kw_only=True)
class ConductorSensorDescription(SensorEntityDescription):
    value_fn: Callable[[dict[str, Any]], Any]
    attrs_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None


def _timestamp(value: str | None) -> datetime | None:
    return dt_util.parse_datetime(value) if value else None


def _system_disk(data: dict[str, Any]) -> dict[str, Any] | None:
    disks = data.get("disks") or []
    for d in disks:
        if str(d.get("name", "")).upper() == "C:":
            return d
    return disks[0] if disks else None


def _user_attrs(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "sessions": [
            {
                "user": s.get("user"),
                "domain": s.get("domain"),
                "state": s.get("state"),
                "remote": s.get("remote"),
                "locked": s.get("locked"),
                "idle_seconds": s.get("idle_seconds"),
                "logon_time": s.get("logon_time"),
                "helper": s.get("helper"),
            }
            for s in interactive_sessions(data)
        ]
    }


def _windows_attrs(data: dict[str, Any]) -> dict[str, Any]:
    windows = data.get("windows") or []
    return {
        "windows": [window_summary(w) for w in windows[:MAX_WINDOWS_IN_ATTRIBUTES]],
        "foreground": next((w.get("title") for w in windows if w.get("foreground")), None),
    }


def _disk_attrs(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "disks": [
            {
                "name": d.get("name"),
                "label": d.get("label"),
                "free_gb": round((d.get("free") or 0) / 1e9, 1),
                "total_gb": round((d.get("total") or 0) / 1e9, 1),
                "percent": d.get("percent"),
            }
            for d in data.get("disks") or []
        ]
    }


def _ip(data: dict[str, Any]) -> str | None:
    for nic in data.get("network") or []:
        if nic.get("ipv4"):
            return nic["ipv4"][0]
    return None


SENSORS: tuple[ConductorSensorDescription, ...] = (
    ConductorSensorDescription(
        key="user",
        value_fn=lambda d: (active_session(d) or {}).get("user"),
        attrs_fn=_user_attrs,
    ),
    ConductorSensorDescription(
        key="idle_time",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        suggested_unit_of_measurement=UnitOfTime.MINUTES,
        suggested_display_precision=0,
        value_fn=lambda d: (active_session(d) or {}).get("idle_seconds"),
    ),
    ConductorSensorDescription(
        key="windows",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(d.get("windows") or []),
        attrs_fn=_windows_attrs,
    ),
    ConductorSensorDescription(
        key="cpu",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value_fn=lambda d: d.get("cpu_percent"),
    ),
    ConductorSensorDescription(
        key="memory",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value_fn=lambda d: (d.get("memory") or {}).get("percent"),
    ),
    ConductorSensorDescription(
        key="system_disk",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value_fn=lambda d: (_system_disk(d) or {}).get("percent"),
        attrs_fn=_disk_attrs,
    ),
    ConductorSensorDescription(
        key="boot_time",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: _timestamp(d.get("boot_time")),
    ),
    ConductorSensorDescription(
        key="shutdown_at",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda d: _timestamp((d.get("shutdown") or {}).get("at")),
    ),
    ConductorSensorDescription(
        key="os",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: " ".join(
            str(v) for v in ((d.get("os") or {}).get("name"), (d.get("os") or {}).get("version")) if v
        )
        or None,
        attrs_fn=lambda d: {"build": (d.get("os") or {}).get("build")},
    ),
    ConductorSensorDescription(
        key="ip_address",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=_ip,
    ),
    ConductorSensorDescription(
        key="agent_version",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda d: (d.get("agent") or {}).get("version"),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConductorConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(ConductorSensor(coordinator, d) for d in SENSORS)


class ConductorSensor(ConductorEntity, SensorEntity):
    entity_description: ConductorSensorDescription

    def __init__(self, coordinator: ConductorCoordinator, description: ConductorSensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        return self.entity_description.value_fn(self.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(self.data)
