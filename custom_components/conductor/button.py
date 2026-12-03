"""Buttons for Conductor: shut down, restart, abort, wake."""

from __future__ import annotations

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import async_power
from .const import DOMAIN
from .coordinator import ConductorConfigEntry, ConductorCoordinator
from .entity import ConductorEntity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConductorConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        [
            ConductorPowerButton(coordinator, "shutdown"),
            ConductorPowerButton(coordinator, "restart"),
            ConductorPowerButton(coordinator, "abort"),
            ConductorWakeButton(coordinator),
            ConductorStartButton(coordinator),
        ]
    )


class ConductorPowerButton(ConductorEntity, ButtonEntity):
    """Starts a shutdown or restart with the configured delay, or aborts it."""

    def __init__(self, coordinator: ConductorCoordinator, action: str) -> None:
        super().__init__(coordinator, action)
        self._action = action
        if action == "restart":
            self._attr_device_class = ButtonDeviceClass.RESTART

    async def async_press(self) -> None:
        await async_power(self.coordinator, self._action)


class ConductorWakeButton(ConductorEntity, ButtonEntity):
    """Sends a Wake-on-LAN packet. Available while the PC is off."""

    def __init__(self, coordinator: ConductorCoordinator) -> None:
        super().__init__(coordinator, "wake")

    @property
    def available(self) -> bool:
        return self.coordinator.mac is not None

    async def async_press(self) -> None:
        try:
            await self.coordinator.async_wake()
        except (OSError, ValueError) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="wake_failed",
                translation_placeholders={"error": str(err)},
            ) from err


class ConductorStartButton(ConductorEntity, ButtonEntity):
    """Starts the PC: power cycle with the plug if configured, otherwise Wake-on-LAN."""

    def __init__(self, coordinator: ConductorCoordinator) -> None:
        super().__init__(coordinator, "start")

    @property
    def available(self) -> bool:
        manager = self.coordinator.power_manager
        return manager is not None and (manager.plug_configured or self.coordinator.mac is not None)

    async def async_press(self) -> None:
        manager = self.coordinator.power_manager
        if manager is None:
            return
        try:
            await manager.async_start()
        except (OSError, ValueError) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="wake_failed",
                translation_placeholders={"error": str(err)},
            ) from err
