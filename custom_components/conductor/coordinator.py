"""Polls the Conductor Agent."""

from __future__ import annotations

import ipaddress
import logging
import socket
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import ConductorAuthError, ConductorClient, ConductorError
from .const import (
    CONF_BROADCAST,
    CONF_MAC,
    CONF_WATCHED_PROGRAMS,
    DEFAULT_BROADCAST,
    DOMAIN,
    SCAN_INTERVAL,
)

if TYPE_CHECKING:
    from .power import PowerManager

_LOGGER = logging.getLogger(__name__)

type ConductorConfigEntry = ConfigEntry[ConductorCoordinator]


class ConductorCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Fetches the status document every few seconds."""

    config_entry: ConductorConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConductorConfigEntry, client: ConductorClient) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {entry.title}",
            update_interval=SCAN_INTERVAL,
        )
        self.client = client
        self.power_manager: PowerManager | None = None

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            data = await self.client.status()
        except ConductorAuthError as err:
            if err.code == "clock_skew":
                raise UpdateFailed(
                    translation_domain=DOMAIN, translation_key="clock_skew"
                ) from err
            raise ConfigEntryAuthFailed(str(err)) from err
        except ConductorError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="unreachable",
                translation_placeholders={"error": str(err)},
            ) from err
        self._remember_mac(data)
        return data

    # ---- Derived values ----

    @property
    def online(self) -> bool:
        return self.last_update_success and self.data is not None

    @property
    def watched_programs(self) -> list[str]:
        return parse_program_list(self.config_entry.options.get(CONF_WATCHED_PROGRAMS, ""))

    @property
    def mac(self) -> str | None:
        return self.config_entry.data.get(CONF_MAC)

    def _remember_mac(self, data: dict[str, Any]) -> None:
        """Store the MAC address for Wake-on-LAN while the PC is reachable."""
        mac = pick_mac(data.get("network") or [], self.config_entry.data.get(CONF_HOST, ""))
        if mac and mac != self.mac:
            self.hass.config_entries.async_update_entry(
                self.config_entry, data={**self.config_entry.data, CONF_MAC: mac}
            )

    async def async_wake(self) -> None:
        mac = self.mac
        if not mac:
            raise ValueError("MAC address unknown")
        broadcast = self.config_entry.options.get(CONF_BROADCAST) or DEFAULT_BROADCAST
        await self.hass.async_add_executor_job(send_magic_packet, mac, broadcast)


def parse_program_list(value: str | list[str]) -> list[str]:
    """'Excel, winword.exe' -> ['excel', 'winword']."""
    items = value if isinstance(value, list) else str(value).replace(";", ",").replace("\n", ",").split(",")
    result: list[str] = []
    for item in items:
        name = item.strip().lower()
        if name.endswith(".exe"):
            name = name[:-4]
        if name and name not in result:
            result.append(name)
    return result


def pick_mac(network: list[dict[str, Any]], host: str) -> str | None:
    """Prefer the adapter that owns the configured address, then wired adapters."""
    try:
        host_ip = str(ipaddress.ip_address(host))
    except ValueError:
        host_ip = ""  # a host name; resolving it here would block the event loop
    for nic in network:
        if host_ip and host_ip in (nic.get("ipv4") or []):
            return nic.get("mac")
    wired = [n for n in network if not n.get("wireless")]
    for nic in wired or network:
        if nic.get("mac"):
            return nic["mac"]
    return None


def send_magic_packet(mac: str, broadcast: str, port: int = 9) -> None:
    raw = bytes.fromhex(mac.replace(":", "").replace("-", ""))
    if len(raw) != 6:
        raise ValueError(f"Invalid MAC address: {mac}")
    packet = b"\xff" * 6 + raw * 16
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.sendto(packet, (broadcast, port))
