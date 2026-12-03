"""Constants for Conductor."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "conductor"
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
