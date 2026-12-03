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
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfInformation, UnitOfTime
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import POWER_STATES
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


def _hw(data: dict[str, Any], key: str) -> Any:
    return (data.get("hardware") or {}).get(key)


def _cpu_name(data: dict[str, Any]) -> str | None:
    cpus = _hw(data, "cpu") or []
    return cpus[0].get("name") if cpus else None


def _cpu_attrs(data: dict[str, Any]) -> dict[str, Any]:
    cpus = _hw(data, "cpu") or []
    cpu = cpus[0] if cpus else {}
    return {
        "cores": cpu.get("cores"),
        "threads": cpu.get("threads"),
        "max_mhz": cpu.get("max_mhz"),
        "sockets": len(cpus),
    }


def _model(data: dict[str, Any]) -> str | None:
    system = _hw(data, "system") or {}
    text = " ".join(str(v) for v in (system.get("manufacturer"), system.get("model")) if v)
    return text or None


def _model_attrs(data: dict[str, Any]) -> dict[str, Any]:
    board = _hw(data, "board") or {}
    bios = _hw(data, "bios") or {}
    return {
        "mainboard": " ".join(str(v) for v in (board.get("manufacturer"), board.get("product")) if v) or None,
        "bios_version": bios.get("version"),
        "bios_date": bios.get("date"),
        "gpus": [g.get("name") for g in _hw(data, "gpus") or []],
        "physical_disks": [
            {
                "model": d.get("model"),
                "type": d.get("type"),
                "nvme": d.get("nvme"),
                "size_gb": round((d.get("size") or 0) / 1e9),
                "health": d.get("health"),
            }
            for d in _hw(data, "physical_disks") or []
        ],
    }


def _gpu(data: dict[str, Any]) -> str | None:
    gpus = [g.get("name") for g in _hw(data, "gpus") or [] if g.get("name")]
    return ", ".join(gpus) or None


def _memory_total(data: dict[str, Any]) -> int | None:
    total = (data.get("memory") or {}).get("total")
    return total or None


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
        key="memory_total",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.BYTES,
        suggested_unit_of_measurement=UnitOfInformation.GIGABYTES,
        suggested_display_precision=0,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_memory_total,
        attrs_fn=lambda d: {
            "modules": (_hw(d, "memory") or {}).get("modules"),
            "speed_mhz": (_hw(d, "memory") or {}).get("speed_mhz"),
        },
    ),
    ConductorSensorDescription(
        key="cpu_model",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_cpu_name,
        attrs_fn=_cpu_attrs,
    ),
    ConductorSensorDescription(
        key="gpu",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_gpu,
    ),
    ConductorSensorDescription(
        key="model",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_model,
        attrs_fn=_model_attrs,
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
    entities: list[SensorEntity] = [ConductorSensor(coordinator, d) for d in SENSORS]
    entities.append(ConductorPowerStateSensor(coordinator))
    async_add_entities(entities)

    # One sensor per drive. Drives can appear later (PC was off at startup, USB disk, ...).
    known: set[str] = set()

    @callback
    def add_drives() -> None:
        new = []
        for disk in (coordinator.data or {}).get("disks") or []:
            name = str(disk.get("name") or "").upper()
            if name and name not in known:
                known.add(name)
                new.append(ConductorDriveSensor(coordinator, name))
        if new:
            async_add_entities(new)

    add_drives()
    entry.async_on_unload(coordinator.async_add_listener(add_drives))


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


class ConductorDriveSensor(ConductorEntity, SensorEntity):
    """Free space of one drive."""

    _attr_device_class = SensorDeviceClass.DATA_SIZE
    _attr_native_unit_of_measurement = UnitOfInformation.BYTES
    _attr_suggested_unit_of_measurement = UnitOfInformation.GIGABYTES
    _attr_suggested_display_precision = 1
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: ConductorCoordinator, drive: str) -> None:
        letter = drive.rstrip(":").lower()
        super().__init__(coordinator, f"drive_{letter}_free")
        self._attr_translation_key = "drive_free"
        self._attr_translation_placeholders = {"drive": drive}
        self._drive = drive

    def _disk(self) -> dict[str, Any] | None:
        for d in self.data.get("disks") or []:
            if str(d.get("name") or "").upper() == self._drive:
                return d
        return None

    @property
    def available(self) -> bool:
        return super().available and self._disk() is not None

    @property
    def native_value(self) -> int | None:
        disk = self._disk()
        return disk.get("free") if disk else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        disk = self._disk()
        if not disk:
            return None
        return {
            "label": disk.get("label") or None,
            "total_gb": round((disk.get("total") or 0) / 1e9, 1),
            "used_percent": disk.get("percent"),
        }


class ConductorPowerStateSensor(ConductorEntity, SensorEntity):
    """on, shutdown_pending, waiting_for_programs, unreachable, standby, discharging, off, starting."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = POWER_STATES

    def __init__(self, coordinator: ConductorCoordinator) -> None:
        super().__init__(coordinator, "power_state")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        manager = self.coordinator.power_manager
        if manager is not None:
            self.async_on_remove(manager.async_add_listener(self.async_write_ha_state))

    @property
    def available(self) -> bool:
        return True

    @property
    def native_value(self) -> str | None:
        manager = self.coordinator.power_manager
        return manager.state if manager else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        manager = self.coordinator.power_manager
        if manager is None:
            return None
        attrs = manager.attributes
        shutdown = (self.data.get("shutdown") or {}) if self.coordinator.online else {}
        attrs["waiting_for"] = shutdown.get("waiting_for") or []
        attrs["shutdown_at"] = shutdown.get("at")
        return attrs
