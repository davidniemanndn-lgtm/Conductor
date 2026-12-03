"""Power plug handling: cut the power after shutdown and use the plug to start the PC.

The PC's BIOS is set to "power on after AC loss". Switching the plug off and on again
therefore starts the PC. Between off and on the power supply needs time to discharge.

Safety rules for switching the plug OFF (all must hold):
  * a plug and a power sensor are configured and the plug is on,
  * the measured power is below the threshold for the hold time (an unavailable or
    non-numeric sensor never counts as low),
  * the agent has not answered for the hold time, and a last direct check fails as well,
  * the auto-off mode allows it (after a shutdown from Home Assistant, or always),
  * no start sequence is running.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.const import STATE_OFF as HA_OFF, STATE_ON as HA_ON
from homeassistant.core import CALLBACK_TYPE, Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .api import ConductorClient, ConductorError
from .const import (
    AUTO_OFF_ALWAYS,
    AUTO_OFF_NEVER,
    CONF_AUTO_OFF,
    CONF_MIN_OFF_TIME,
    CONF_PLUG,
    CONF_POWER_HOLD,
    CONF_POWER_SENSOR,
    CONF_POWER_THRESHOLD,
    DEFAULT_AUTO_OFF,
    DEFAULT_MIN_OFF_TIME,
    DEFAULT_POWER_HOLD,
    DEFAULT_POWER_THRESHOLD,
    DOMAIN,
    SHUTDOWN_CUT_WINDOW,
    START_TIMEOUT,
    STATE_DISCHARGING,
    STATE_OFF,
    STATE_ON,
    STATE_SHUTDOWN_PENDING,
    STATE_STANDBY,
    STATE_STARTING,
    STATE_UNREACHABLE,
    STATE_WAITING_FOR_PROGRAMS,
)

if TYPE_CHECKING:
    from .coordinator import ConductorCoordinator

_LOGGER = logging.getLogger(__name__)

TICK = timedelta(seconds=5)
STORAGE_VERSION = 1


class PowerManager:
    """Tracks the power state of one PC and drives the plug."""

    def __init__(self, hass: HomeAssistant, coordinator: ConductorCoordinator) -> None:
        self.hass = hass
        self.coordinator = coordinator
        entry = coordinator.config_entry
        options = entry.options
        self.plug: str | None = options.get(CONF_PLUG) or None
        self.sensor: str | None = options.get(CONF_POWER_SENSOR) or None
        self.threshold = float(options.get(CONF_POWER_THRESHOLD, DEFAULT_POWER_THRESHOLD))
        self.hold = timedelta(seconds=int(options.get(CONF_POWER_HOLD, DEFAULT_POWER_HOLD)))
        self.min_off = timedelta(seconds=int(options.get(CONF_MIN_OFF_TIME, DEFAULT_MIN_OFF_TIME)))
        self.auto_off = options.get(CONF_AUTO_OFF, DEFAULT_AUTO_OFF)

        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}.power")
        self.off_since: datetime | None = None
        self.shutdown_requested_at: datetime | None = None
        self._low_since: datetime | None = None
        self._offline_since: datetime | None = None
        self._phase: str | None = None  # STATE_DISCHARGING | STATE_STARTING while starting
        self._phase_until: datetime | None = None
        self._start_task: asyncio.Task[None] | None = None
        self._cutting = False
        self._unsubs: list[CALLBACK_TYPE] = []
        self._listeners: list[CALLBACK_TYPE] = []

    # ---- Lifecycle ----

    @property
    def plug_configured(self) -> bool:
        return self.plug is not None

    async def async_setup(self) -> None:
        stored = await self._store.async_load() or {}
        self.off_since = _parse(stored.get("off_since"))
        self.shutdown_requested_at = _parse(stored.get("shutdown_requested_at"))
        if self.plug and self._plug_state() == HA_OFF and self.off_since is None:
            # Unknown since when: assume just now, so the full discharge time applies.
            self.off_since = dt_util.utcnow()
        watch = [e for e in (self.plug, self.sensor) if e]
        if watch:
            self._unsubs.append(async_track_state_change_event(self.hass, watch, self._state_changed))
        self._unsubs.append(async_track_time_interval(self.hass, self._tick, TICK))
        self._unsubs.append(self.coordinator.async_add_listener(self._evaluate))
        self._evaluate()

    async def async_unload(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._start_task and not self._start_task.done():
            self._start_task.cancel()

    @callback
    def async_add_listener(self, update: CALLBACK_TYPE) -> CALLBACK_TYPE:
        self._listeners.append(update)

        def remove() -> None:
            self._listeners.remove(update)

        return remove

    @callback
    def _notify(self) -> None:
        for update in list(self._listeners):
            update()

    # ---- State ----

    @property
    def state(self) -> str:
        data = self.coordinator.data or {}
        if self._phase == STATE_DISCHARGING:
            return STATE_DISCHARGING
        if self.coordinator.online:
            shutdown = data.get("shutdown") or {}
            if shutdown.get("pending"):
                if shutdown.get("phase") == "waiting_for_programs":
                    return STATE_WAITING_FOR_PROGRAMS
                return STATE_SHUTDOWN_PENDING
            return STATE_ON
        if self._phase == STATE_STARTING:
            return STATE_STARTING
        if self.plug and self._plug_state() == HA_OFF:
            return STATE_DISCHARGING if self.discharging else STATE_OFF
        power = self.power
        if power is not None and power >= self.threshold:
            return STATE_UNREACHABLE
        return STATE_STANDBY if self.sensor or self.plug else STATE_UNREACHABLE

    @property
    def power(self) -> float | None:
        """Current power in W, or None if unknown."""
        if not self.sensor:
            return None
        state = self.hass.states.get(self.sensor)
        if state is None:
            return None
        try:
            value = float(state.state)
        except (TypeError, ValueError):
            return None
        unit = state.attributes.get("unit_of_measurement")
        if unit == "kW":
            value *= 1000
        elif unit == "mW":
            value /= 1000
        return value

    @property
    def discharging(self) -> bool:
        return self.off_since is not None and dt_util.utcnow() - self.off_since < self.min_off

    @property
    def ready_at(self) -> datetime | None:
        """When the plug may be switched on again."""
        if self.off_since is None:
            return None
        return self.off_since + self.min_off

    @property
    def attributes(self) -> dict[str, Any]:
        return {
            "power": self.power,
            "threshold": self.threshold,
            "plug": self.plug,
            "plug_state": self._plug_state() if self.plug else None,
            "off_since": self.off_since.isoformat() if self.off_since else None,
            "ready_at": self.ready_at.isoformat() if self.ready_at and self.discharging else None,
            "auto_off": self.auto_off,
            "shutdown_requested_at": self.shutdown_requested_at.isoformat() if self.shutdown_requested_at else None,
        }

    def _plug_state(self) -> str | None:
        if not self.plug:
            return None
        state = self.hass.states.get(self.plug)
        return state.state if state else None

    # ---- Events ----

    @callback
    def _state_changed(self, event: Event[EventStateChangedData]) -> None:
        if event.data["entity_id"] == self.plug:
            new = event.data["new_state"]
            old = event.data["old_state"]
            if new is not None and new.state == HA_OFF and (old is None or old.state != HA_OFF):
                self.off_since = dt_util.utcnow()
                self._save()
        self._evaluate()

    @callback
    def _tick(self, _now: datetime) -> None:
        self._evaluate()

    @callback
    def _evaluate(self) -> None:
        now = dt_util.utcnow()
        power = self.power
        if power is not None and power < self.threshold:
            self._low_since = self._low_since or now
        else:
            self._low_since = None
        if self.coordinator.online:
            self._offline_since = None
            if self._phase == STATE_STARTING:
                self._phase = None
            # Shutdown requested but the PC answers without one pending (aborted at the PC):
            # do not cut the power later when it goes to sleep.
            shutdown = (self.coordinator.data or {}).get("shutdown") or {}
            if (
                self.shutdown_requested_at
                and not shutdown.get("pending")
                and now - self.shutdown_requested_at > timedelta(seconds=30)
            ):
                self.shutdown_requested_at = None
                self._save()
        else:
            self._offline_since = self._offline_since or now
        if self._phase == STATE_STARTING and self._phase_until and now > self._phase_until:
            self._phase = None
        if self.shutdown_requested_at and now - self.shutdown_requested_at > SHUTDOWN_CUT_WINDOW:
            self.shutdown_requested_at = None
            self._save()

        if self._may_cut(now):
            self._cutting = True
            self.hass.async_create_task(self._cut_power(), eager_start=False)
        self._notify()

    def _may_cut(self, now: datetime) -> bool:
        if not (self.plug and self.sensor) or self._cutting:
            return False
        if self.auto_off == AUTO_OFF_NEVER:
            return False
        if self.auto_off != AUTO_OFF_ALWAYS and self.shutdown_requested_at is None:
            return False
        if self._start_task and not self._start_task.done():
            return False
        if self._plug_state() != HA_ON:
            return False
        if self._low_since is None or now - self._low_since < self.hold:
            return False
        return self._offline_since is not None and now - self._offline_since >= self.hold

    async def _cut_power(self) -> None:
        try:
            if await self._agent_answers():
                _LOGGER.warning("%s: power is low but the agent still answers; plug stays on", self.plug)
                return
            _LOGGER.info("Switching off %s: PC is off (%.1f W)", self.plug, self.power or 0)
            await self.hass.services.async_call("switch", "turn_off", {"entity_id": self.plug}, blocking=True)
            self.off_since = dt_util.utcnow()
            self.shutdown_requested_at = None
            self._save()
        except HomeAssistantError as err:
            _LOGGER.error("Could not switch off %s: %s", self.plug, err)
        finally:
            self._cutting = False
            self._evaluate()

    async def _agent_answers(self) -> bool:
        client: ConductorClient = self.coordinator.client
        try:
            await asyncio.wait_for(client.status(), timeout=5)
        except (ConductorError, TimeoutError):
            return False
        return True

    # ---- Commands ----

    @callback
    def shutdown_requested(self) -> None:
        """A shutdown was sent from Home Assistant: the plug may be cut afterwards."""
        self.shutdown_requested_at = dt_util.utcnow()
        self._save()
        self._notify()

    @callback
    def shutdown_aborted(self) -> None:
        self.shutdown_requested_at = None
        self._save()
        self._notify()

    async def async_start(self) -> None:
        """Start the PC with the plug (power cycle) or Wake-on-LAN."""
        if self.coordinator.online:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="already_on")
        if self._start_task and not self._start_task.done():
            return
        if not self.plug:
            await self.coordinator.async_wake()
            self._phase = STATE_STARTING
            self._phase_until = dt_util.utcnow() + START_TIMEOUT
            self._notify()
            return
        if self._plug_state() in (None, "unavailable", "unknown"):
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="plug_unavailable", translation_placeholders={"plug": self.plug}
            )
        self._start_task = self.hass.async_create_background_task(self._start_sequence(), f"{DOMAIN} start")

    async def _start_sequence(self) -> None:
        try:
            if self._plug_state() == HA_ON:
                power = self.power
                if power is not None and power >= self.threshold:
                    # The PC draws power: it is running or booting, just without the agent.
                    _LOGGER.info("%s draws %.1f W; not cycling the plug", self.plug, power)
                    if self.coordinator.mac:
                        await self.coordinator.async_wake()
                    return
                await self.hass.services.async_call("switch", "turn_off", {"entity_id": self.plug}, blocking=True)
                self.off_since = dt_util.utcnow()
                self._save()

            if self.off_since is None:
                self.off_since = dt_util.utcnow()
            remaining = (self.off_since + self.min_off - dt_util.utcnow()).total_seconds()
            if remaining > 0:
                self._phase = STATE_DISCHARGING
                self._phase_until = self.off_since + self.min_off
                self._notify()
                await asyncio.sleep(remaining)

            self._phase = STATE_STARTING
            self._phase_until = dt_util.utcnow() + START_TIMEOUT
            self._notify()
            await self.hass.services.async_call("switch", "turn_on", {"entity_id": self.plug}, blocking=True)
            self.off_since = None
            self._save()
        except HomeAssistantError as err:
            _LOGGER.error("Start of %s failed: %s", self.coordinator.config_entry.title, err)
            self._phase = None
        finally:
            if self._phase == STATE_DISCHARGING:
                self._phase = None
            self._notify()

    @callback
    def _save(self) -> None:
        self._store.async_delay_save(
            lambda: {
                "off_since": self.off_since.isoformat() if self.off_since else None,
                "shutdown_requested_at": self.shutdown_requested_at.isoformat()
                if self.shutdown_requested_at
                else None,
            },
            1,
        )


def _parse(value: str | None) -> datetime | None:
    return dt_util.parse_datetime(value) if value else None
