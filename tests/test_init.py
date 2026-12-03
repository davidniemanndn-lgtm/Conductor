"""Setup, entities, buttons and service."""

from __future__ import annotations

from unittest.mock import patch

from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PORT, STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from custom_components.conductor.const import (
    CONF_KEY,
    CONF_MAC,
    CONF_SHUTDOWN_DELAY,
    CONF_WATCHED_PROGRAMS,
    DOMAIN,
)

from .fake_agent import KEY


def _entry(port: int, **options) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id="1234abcd-machine",
        title="BUERO-PC",
        data={CONF_HOST: "127.0.0.1", CONF_PORT: port, CONF_KEY: KEY},
        options=options,
    )


async def test_entities(hass: HomeAssistant, agent) -> None:
    fake, port = agent
    entry = _entry(port, **{CONF_WATCHED_PROGRAMS: "excel, notepad"})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED

    assert hass.states.get("binary_sensor.buero_pc_online").state == STATE_ON
    assert hass.states.get("binary_sensor.buero_pc_user_logged_in").state == STATE_ON
    assert hass.states.get("sensor.buero_pc_user").state == "anna"
    assert hass.states.get("sensor.buero_pc_cpu_load").state == "12.5"
    assert hass.states.get("sensor.buero_pc_open_windows").state == "2"

    waiting = hass.states.get("binary_sensor.buero_pc_waiting_for_input")
    assert waiting.state == STATE_ON
    assert waiting.attributes["windows"][0]["buttons"] == ["Speichern", "Nicht speichern"]

    programs = hass.states.get("binary_sensor.buero_pc_watched_programs_running")
    assert programs.state == STATE_ON
    assert [p["name"] for p in programs.attributes["running"]] == ["EXCEL"]
    assert programs.attributes["running"][0]["windows"] == ["Umsatz.xlsx - Excel", "Microsoft Excel"]

    # MAC learned for Wake-on-LAN
    assert entry.data[CONF_MAC] == "aa:bb:cc:dd:ee:ff"
    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, "1234abcd-machine")})
    assert device.name == "BUERO-PC"


async def test_buttons_and_service(hass: HomeAssistant, agent) -> None:
    fake, port = agent
    entry = _entry(port, **{CONF_SHUTDOWN_DELAY: 300})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    await hass.services.async_call("button", "press", {"entity_id": "button.buero_pc_shut_down"}, blocking=True)
    assert fake.power_calls[-1] == {"action": "shutdown", "delay": 300, "force": False}
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.buero_pc_shutdown_pending").state == STATE_ON

    await hass.services.async_call("button", "press", {"entity_id": "button.buero_pc_abort_shutdown"}, blocking=True)
    assert fake.power_calls[-1]["action"] == "abort"

    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, "1234abcd-machine")})
    await hass.services.async_call(
        DOMAIN, "power",
        {"device_id": device.id, "action": "restart", "delay": 10, "message": "Update", "force": True},
        blocking=True,
    )
    assert fake.power_calls[-1] == {"action": "restart", "delay": 10, "force": True, "message": "Update"}

    with patch("custom_components.conductor.coordinator.send_magic_packet") as wol:
        await hass.services.async_call("button", "press", {"entity_id": "button.buero_pc_wake_up"}, blocking=True)
    wol.assert_called_once_with("aa:bb:cc:dd:ee:ff", "255.255.255.255")


async def test_pc_off(hass: HomeAssistant, socket_enabled) -> None:
    """A switched-off PC loads fine: online is off, wake works with a known MAC."""
    entry = _entry(1)
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_MAC: "aa:bb:cc:dd:ee:ff"})
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get("binary_sensor.buero_pc_online").state == STATE_OFF
    assert hass.states.get("sensor.buero_pc_user").state == STATE_UNAVAILABLE
    assert hass.states.get("button.buero_pc_wake_up").state != STATE_UNAVAILABLE


async def test_wrong_key_starts_reauth(hass: HomeAssistant, agent) -> None:
    _, port = agent
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="1234abcd-machine", title="BUERO-PC",
        data={CONF_HOST: "127.0.0.1", CONF_PORT: port, CONF_KEY: "wrong-key-0123456789"},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert any(f["context"]["source"] == "reauth" for f in flows)
