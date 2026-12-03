"""Config and options flow."""

from __future__ import annotations

from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.conductor.const import (
    CONF_BROADCAST,
    CONF_FORCE,
    CONF_KEY,
    CONF_SHUTDOWN_DELAY,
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
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_WATCHED_PROGRAMS: "Excel.exe; winword\nexcel",
            CONF_SHUTDOWN_DELAY: 90,
            CONF_FORCE: False,
            CONF_BROADCAST: "192.168.1.255",
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_WATCHED_PROGRAMS] == "excel, winword"
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.buero_pc_watched_programs_running") is not None
