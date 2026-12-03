"""Config and options flow."""

from __future__ import annotations

from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.conductor.const import (
    CONF_AUTO_OFF,
    CONF_BROADCAST,
    CONF_FORCE,
    CONF_KEY,
    CONF_MAX_WAIT,
    CONF_MIN_OFF_TIME,
    CONF_PLUG,
    CONF_POWER_HOLD,
    CONF_POWER_SENSOR,
    CONF_POWER_THRESHOLD,
    CONF_SCREENSHOT_WIDTH,
    CONF_SHUTDOWN_DELAY,
    CONF_WAIT_FOR_PROGRAMS,
    CONF_WATCHED_PROGRAMS,
    DOMAIN,
)

from .fake_agent import KEY


async def test_user_flow(hass: HomeAssistant, agent) -> None:
    _, port = agent
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "127.0.0.1", CONF_PORT: port, CONF_KEY: "wrong-key-0123456789"}
    )
    assert result["errors"] == {"base": "invalid_auth"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "127.0.0.1", CONF_PORT: 1, CONF_KEY: KEY}
    )
    assert result["errors"] == {"base": "cannot_connect"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: " 127.0.0.1 ", CONF_PORT: port, CONF_KEY: KEY}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "BUERO-PC"
    assert result["result"].unique_id == "1234abcd-machine"
    assert result["data"] == {CONF_HOST: "127.0.0.1", CONF_PORT: port, CONF_KEY: KEY}

    # Same PC again -> aborted
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "127.0.0.1", CONF_PORT: port, CONF_KEY: KEY}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_options_flow(hass: HomeAssistant, agent) -> None:
    _, port = agent
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "127.0.0.1", CONF_PORT: port, CONF_KEY: KEY}
    )
    entry = result["result"]
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    # Plug without power sensor and with auto-off is refused
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "shutdown": {CONF_SHUTDOWN_DELAY: 90, CONF_WAIT_FOR_PROGRAMS: True, CONF_MAX_WAIT: 0, CONF_FORCE: False},
            "screen": {CONF_SCREENSHOT_WIDTH: 1280},
            "power_plug": {CONF_PLUG: "switch.pc_plug", CONF_POWER_THRESHOLD: 10, CONF_POWER_HOLD: 60,
                           CONF_MIN_OFF_TIME: 30, CONF_AUTO_OFF: "after_shutdown", CONF_BROADCAST: "255.255.255.255"},
        },
    )
    assert result["errors"] == {"base": "power_sensor_required"}

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "shutdown": {
                CONF_WATCHED_PROGRAMS: "Excel.exe; winword\nexcel",
                CONF_WAIT_FOR_PROGRAMS: True,
                CONF_MAX_WAIT: 30,
                CONF_SHUTDOWN_DELAY: 90,
                CONF_FORCE: False,
            },
            "screen": {CONF_SCREENSHOT_WIDTH: 960},
            "power_plug": {
                CONF_PLUG: "switch.pc_plug",
                CONF_POWER_SENSOR: "sensor.pc_plug_power",
                CONF_POWER_THRESHOLD: 8.5,
                CONF_POWER_HOLD: 30,
                CONF_MIN_OFF_TIME: 45,
                CONF_AUTO_OFF: "after_shutdown",
                CONF_BROADCAST: "192.168.1.255",
            },
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_WATCHED_PROGRAMS] == "excel, winword"
    assert entry.options[CONF_MAX_WAIT] == 30
    assert entry.options[CONF_PLUG] == "switch.pc_plug"
    assert entry.options[CONF_MIN_OFF_TIME] == 45
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.buero_pc_watched_programs_running") is not None
