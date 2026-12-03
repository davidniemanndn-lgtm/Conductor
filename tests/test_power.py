"""Shutdown with waiting for programs, screenshot camera, hardware sensors and the power plug."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed, async_mock_service

from homeassistant.const import CONF_HOST, CONF_PORT, STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.conductor.const import (
    CONF_AUTO_OFF,
    CONF_KEY,
    CONF_MAX_WAIT,
    CONF_MIN_OFF_TIME,
    CONF_PLUG,
    CONF_POWER_HOLD,
    CONF_POWER_SENSOR,
    CONF_POWER_THRESHOLD,
    CONF_WATCHED_PROGRAMS,
    DOMAIN,
)

from .fake_agent import KEY

PLUG = "switch.pc_plug"
POWER = "sensor.pc_plug_power"


def _entry(port: int, **options) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id="1234abcd-machine",
        title="BUERO-PC",
        data={CONF_HOST: "127.0.0.1", CONF_PORT: port, CONF_KEY: KEY},
        options=options,
    )


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def _plug_options(**extra) -> dict:
    return {
        CONF_PLUG: PLUG,
        CONF_POWER_SENSOR: POWER,
        CONF_POWER_THRESHOLD: 10,
        CONF_POWER_HOLD: 30,
        CONF_MIN_OFF_TIME: 20,
        CONF_AUTO_OFF: "after_shutdown",
        **extra,
    }


async def test_shutdown_waits_for_programs(hass: HomeAssistant, agent) -> None:
    fake, port = agent
    await _setup(hass, _entry(port, **{CONF_WATCHED_PROGRAMS: "excel, notepad", CONF_MAX_WAIT: 15}))

    await hass.services.async_call("button", "press", {"entity_id": "button.buero_pc_shut_down"}, blocking=True)
    call = fake.power_calls[-1]
    assert call["wait_for"] == ["excel", "notepad"]
    assert call["max_wait"] == 900
    await hass.async_block_till_done()
    state = hass.states.get("sensor.buero_pc_power_state")
    assert state.state == "waiting_for_programs"
    assert state.attributes["waiting_for"] == ["excel"]


async def test_hardware_and_drive_sensors(hass: HomeAssistant, agent) -> None:
    _, port = agent
    await _setup(hass, _entry(port))
    assert hass.states.get("sensor.buero_pc_processor").state == "Intel(R) Core(TM) i7-12700"
    assert hass.states.get("sensor.buero_pc_processor").attributes["threads"] == 20
    assert hass.states.get("sensor.buero_pc_model").attributes["physical_disks"][0]["type"] == "SSD"
    drive = hass.states.get("sensor.buero_pc_free_space_c")
    assert drive is not None
    assert float(drive.state) == pytest.approx(200.0)
    assert hass.states.get("binary_sensor.buero_pc_drive_health").state == STATE_OFF


async def test_camera(hass: HomeAssistant, agent) -> None:
    fake, port = agent
    await _setup(hass, _entry(port))
    from homeassistant.components.camera import async_get_image  # noqa: PLC0415

    image = await async_get_image(hass, "camera.buero_pc_screen")
    assert image.content_type == "image/jpeg"
    assert image.content.startswith(b"\xff\xd8")

    fake.screenshot_error = "screen_unavailable"
    with patch("custom_components.conductor.camera.CACHE_SECONDS", 0):
        with pytest.raises(HomeAssistantError):
            await async_get_image(hass, "camera.buero_pc_screen")
    assert hass.states.get("camera.buero_pc_screen").attributes["error"] == "screen_unavailable"


async def test_plug_cut_after_shutdown(hass: HomeAssistant, agent, freezer: FrozenDateTimeFactory) -> None:
    """After a shutdown from HA: agent gone + low power for the hold time -> plug off."""
    fake, port = agent
    hass.states.async_set(PLUG, STATE_ON)
    hass.states.async_set(POWER, "65.0", {"unit_of_measurement": "W"})
    turn_off = async_mock_service(hass, "switch", "turn_off")
    await _setup(hass, _entry(port, **_plug_options()))
    assert hass.states.get("sensor.buero_pc_power_state").state == "on"

    # Low power alone while the agent answers: nothing happens
    hass.states.async_set(POWER, "3.0", {"unit_of_measurement": "W"})
    freezer.tick(timedelta(seconds=60))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert turn_off == []

    await hass.services.async_call("button", "press", {"entity_id": "button.buero_pc_shut_down"}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.buero_pc_power_state").state == "shutdown_pending"

    # PC goes away
    await fake_server_down(hass, agent)
    assert hass.states.get("sensor.buero_pc_power_state").state == "standby"
    freezer.tick(timedelta(seconds=10))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert turn_off == []  # hold time not reached yet

    freezer.tick(timedelta(seconds=35))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert len(turn_off) == 1
    assert turn_off[0].data["entity_id"] == PLUG


async def test_no_cut_without_ha_shutdown(hass: HomeAssistant, agent, freezer: FrozenDateTimeFactory) -> None:
    """Mode 'after_shutdown': a PC that went to sleep on its own keeps its power."""
    hass.states.async_set(PLUG, STATE_ON)
    hass.states.async_set(POWER, "2.0", {"unit_of_measurement": "W"})
    turn_off = async_mock_service(hass, "switch", "turn_off")
    _, port = agent
    await _setup(hass, _entry(port, **_plug_options()))
    await fake_server_down(hass, agent)
    for _ in range(5):
        freezer.tick(timedelta(seconds=30))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert turn_off == []


async def test_no_cut_with_unknown_power(hass: HomeAssistant, agent, freezer: FrozenDateTimeFactory) -> None:
    hass.states.async_set(PLUG, STATE_ON)
    hass.states.async_set(POWER, "unavailable")
    turn_off = async_mock_service(hass, "switch", "turn_off")
    _, port = agent
    await _setup(hass, _entry(port, **_plug_options(**{CONF_AUTO_OFF: "always"})))
    await fake_server_down(hass, agent)
    for _ in range(5):
        freezer.tick(timedelta(seconds=30))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert turn_off == []


async def test_start_waits_for_discharge(hass: HomeAssistant, socket_enabled, freezer: FrozenDateTimeFactory) -> None:
    """Plug off since 5 s, discharge time 20 s: start switches on only after 15 more seconds."""
    hass.states.async_set(PLUG, STATE_ON)
    hass.states.async_set(POWER, "1.0", {"unit_of_measurement": "W"})
    turn_on = async_mock_service(hass, "switch", "turn_on")
    async_mock_service(hass, "switch", "turn_off")
    entry = _entry(1, **_plug_options())
    await _setup(hass, entry)
    hass.states.async_set(PLUG, STATE_OFF)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.buero_pc_power_state").state == "discharging"

    freezer.tick(timedelta(seconds=5))
    await hass.services.async_call("button", "press", {"entity_id": "button.buero_pc_start"}, blocking=True)
    await hass.async_block_till_done()
    assert turn_on == []
    assert hass.states.get("sensor.buero_pc_power_state").state == "discharging"

    freezer.tick(timedelta(seconds=16))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert len(turn_on) == 1
    assert hass.states.get("sensor.buero_pc_power_state").state == "starting"


async def test_start_cycles_plug_in_standby(hass: HomeAssistant, socket_enabled, freezer: FrozenDateTimeFactory) -> None:
    """Plug on, PC in soft-off: off, wait the discharge time, on."""
    hass.states.async_set(PLUG, STATE_ON)
    hass.states.async_set(POWER, "1.5", {"unit_of_measurement": "W"})
    calls = []

    async def record(call):
        calls.append(call.service)
        hass.states.async_set(PLUG, STATE_OFF if call.service == "turn_off" else STATE_ON)

    hass.services.async_register("switch", "turn_off", record)
    hass.services.async_register("switch", "turn_on", record)
    await _setup(hass, _entry(1, **_plug_options()))

    await hass.services.async_call("button", "press", {"entity_id": "button.buero_pc_start"}, blocking=True)
    await hass.async_block_till_done()
    assert calls == ["turn_off"]
    freezer.tick(timedelta(seconds=21))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert calls == ["turn_off", "turn_on"]


async def test_start_does_not_cycle_running_pc(hass: HomeAssistant, socket_enabled) -> None:
    """Plug on and the PC draws power (agent missing): never cut the power."""
    hass.states.async_set(PLUG, STATE_ON)
    hass.states.async_set(POWER, "80", {"unit_of_measurement": "W"})
    turn_off = async_mock_service(hass, "switch", "turn_off")
    await _setup(hass, _entry(1, **_plug_options()))
    assert hass.states.get("sensor.buero_pc_power_state").state == "unreachable"
    await hass.services.async_call("button", "press", {"entity_id": "button.buero_pc_start"}, blocking=True)
    await hass.async_block_till_done()
    assert turn_off == []


async def fake_server_down(hass: HomeAssistant, agent) -> None:
    """Point the client at a closed port and refresh."""
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    coordinator = entry.runtime_data
    coordinator.client._port = 1
    await coordinator.async_refresh()
    await hass.async_block_till_done()
