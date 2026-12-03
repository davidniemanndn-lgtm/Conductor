"""Constants for Conductor."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "conductor"
VERSION: Final = "0.2.0"  # keep in sync with manifest.json
MANUFACTURER: Final = "Conductor"

CONF_KEY: Final = "key"
CONF_MAC: Final = "mac"
CONF_MACHINE_ID: Final = "machine_id"

CONF_WATCHED_PROGRAMS: Final = "watched_programs"
CONF_SHUTDOWN_DELAY: Final = "shutdown_delay"
CONF_SHUTDOWN_MESSAGE: Final = "shutdown_message"
CONF_FORCE: Final = "force"
CONF_BROADCAST: Final = "broadcast_address"

DEFAULT_PORT: Final = 8765
DEFAULT_SHUTDOWN_DELAY: Final = 60
DEFAULT_BROADCAST: Final = "255.255.255.255"
MAX_SHUTDOWN_DELAY: Final = 24 * 3600

SCAN_INTERVAL: Final = timedelta(seconds=10)

SERVICE_POWER: Final = "power"
ATTR_ACTION: Final = "action"
ATTR_DELAY: Final = "delay"
ATTR_MESSAGE: Final = "message"

CONF_WAIT_FOR_PROGRAMS: Final = "wait_for_programs"
CONF_MAX_WAIT: Final = "max_wait_minutes"
CONF_SCREENSHOT_WIDTH: Final = "screenshot_width"

CONF_PLUG: Final = "plug_switch"
CONF_POWER_SENSOR: Final = "power_sensor"
CONF_POWER_THRESHOLD: Final = "power_threshold"
CONF_POWER_HOLD: Final = "power_hold_seconds"
CONF_MIN_OFF_TIME: Final = "min_off_seconds"
CONF_AUTO_OFF: Final = "auto_off"

AUTO_OFF_NEVER: Final = "never"
AUTO_OFF_AFTER_SHUTDOWN: Final = "after_shutdown"
AUTO_OFF_ALWAYS: Final = "always"

DEFAULT_SCREENSHOT_WIDTH: Final = 1280
DEFAULT_POWER_THRESHOLD: Final = 10.0
DEFAULT_POWER_HOLD: Final = 120
DEFAULT_MIN_OFF_TIME: Final = 30
DEFAULT_AUTO_OFF: Final = AUTO_OFF_AFTER_SHUTDOWN

# How long a shutdown requested in Home Assistant allows cutting the power afterwards.
SHUTDOWN_CUT_WINDOW: Final = timedelta(hours=2)
# How long to wait for the agent after switching the plug on.
START_TIMEOUT: Final = timedelta(minutes=5)

STATE_ON: Final = "on"
STATE_SHUTDOWN_PENDING: Final = "shutdown_pending"
STATE_WAITING_FOR_PROGRAMS: Final = "waiting_for_programs"
STATE_UNREACHABLE: Final = "unreachable"
STATE_STANDBY: Final = "standby"
STATE_DISCHARGING: Final = "discharging"
STATE_OFF: Final = "off"
STATE_STARTING: Final = "starting"
POWER_STATES: Final = [
    STATE_ON,
    STATE_SHUTDOWN_PENDING,
    STATE_WAITING_FOR_PROGRAMS,
    STATE_UNREACHABLE,
    STATE_STANDBY,
    STATE_DISCHARGING,
    STATE_OFF,
    STATE_STARTING,
]
