"""A stand-in for the Windows agent that implements the same signed protocol."""

from __future__ import annotations

import copy
import hashlib
import hmac
import json
import time
from typing import Any

from aiohttp import web

from custom_components.conductor.api import decrypt, encrypt, encryption_key

KEY = "test-key-0123456789abcdef"

STATUS: dict[str, Any] = {
    "agent": {"version": "0.1.0", "machine_id": "1234abcd-machine", "hostname": "BUERO-PC", "started": "2026-12-03T07:00:00Z"},
    "time": "2026-12-03T08:00:00Z",
    "os": {"name": "Windows 11 Pro", "version": "24H2", "build": "26100.2605"},
    "uptime_seconds": 3600,
    "boot_time": "2026-12-03T07:00:00Z",
    "cpu_percent": 12.5,
    "memory": {"total": 17179869184, "used": 8589934592, "percent": 50.0},
    "disks": [{"name": "C:", "label": "", "total": 500000000000, "free": 200000000000, "percent": 60.0}],
    "network": [{"name": "Ethernet", "mac": "aa:bb:cc:dd:ee:ff", "ipv4": ["127.0.0.1"], "speed": 1000000000, "wireless": False}],
    "sessions": [
        {"id": 1, "user": "anna", "domain": "BUERO", "state": "active", "station": "Console", "remote": False,
         "locked": False, "idle_seconds": 120, "logon_time": "2026-12-03T07:01:00Z", "helper": True}
    ],
    "windows": [
        {"hwnd": 1, "pid": 100, "process": "EXCEL", "title": "Umsatz.xlsx - Excel", "class": "XLMAIN",
         "dialog": False, "waiting": False, "hung": False, "foreground": False, "session": 1, "user": "anna"},
        {"hwnd": 2, "pid": 100, "process": "EXCEL", "title": "Microsoft Excel", "class": "#32770",
         "dialog": True, "waiting": True, "hung": False, "foreground": True, "owner": 1,
         "text": "Möchten Sie die Änderungen speichern?",
         "buttons": [{"text": "Speichern", "enabled": True, "id": 6}, {"text": "Nicht speichern", "enabled": True, "id": 7}],
         "session": 1, "user": "anna"},
    ],
    "processes": [{"name": "EXCEL", "session": 1, "count": 1}, {"name": "explorer", "session": 1, "count": 1}],
    "rdp": {"enabled": True, "active_sessions": 0},
    "shutdown": {"pending": False, "action": None, "phase": None, "at": None, "force": False,
                 "waiting_for": [], "wait_until": None},
    "hardware": {
        "cpu": [{"name": "Intel(R) Core(TM) i7-12700", "manufacturer": "GenuineIntel", "cores": 12, "threads": 20, "max_mhz": 2100}],
        "memory": {"total": 17179869184, "modules": 2, "speed_mhz": 3200},
        "system": {"manufacturer": "Dell Inc.", "model": "OptiPlex 7000"},
        "board": {"manufacturer": "Dell Inc.", "product": "0ABC12"},
        "bios": {"manufacturer": "Dell Inc.", "version": "1.20.0", "date": "2025-05-01"},
        "gpus": [{"name": "Intel(R) UHD Graphics 770", "driver": "31.0.101.5186"}],
        "physical_disks": [{"model": "Samsung SSD 980 1TB", "type": "SSD", "nvme": True, "size": 1000204886016, "health": "healthy"}],
    },
    "features": {"screenshots": True, "encryption": "aes-256-cbc"},
}

# 1x1 white JPEG
JPEG_B64 = (
    "/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAP//////////////////////////////////////////////////////////////////////"
    "////////////////////////////////////////////////wAALCAABAAEBAREA/8QAFAABAAAAAAAAAAAAAAAAAAAAA//EABQQAQAA"
    "AAAAAAAAAAAAAAAAAAD/2gAIAQEAAD8AN//Z"
)


def _sign(key: str, text: str) -> str:
    return hmac.new(key.encode(), text.encode(), hashlib.sha256).hexdigest()


class FakeAgent:
    def __init__(self, key: str = KEY) -> None:
        self.key = key
        self.status = copy.deepcopy(STATUS)
        self.power_calls: list[dict[str, Any]] = []
        self.nonces: set[str] = set()
        self.clock_offset = 0
        self.tamper_response = False
        self.screenshot_error: str | None = None
        self.screenshot_calls = 0
        self.enc_key = encryption_key(key)
        self.app = web.Application()
        self.app.router.add_route("*", "/{tail:.*}", self.handle)

    def _respond(self, status: int, payload: dict[str, Any], nonce: str | None) -> web.Response:
        body = json.dumps(payload).encode()
        headers = {}
        if nonce and status != 401:
            body = encrypt(self.enc_key, body)
            headers["X-Conductor-Encrypted"] = "1"
        if nonce:
            sig = _sign(self.key, "\n".join(("response", nonce, str(status), hashlib.sha256(body).hexdigest())))
            headers["X-Conductor-Signature"] = sig
        if self.tamper_response:
            body = body[:-1] + bytes([body[-1] ^ 1])
        return web.Response(status=status, body=body, headers=headers, content_type="application/octet-stream")

    async def handle(self, request: web.Request) -> web.Response:
        body = await request.read()
        ts = request.headers.get("X-Conductor-Timestamp", "")
        nonce = request.headers.get("X-Conductor-Nonce", "")
        sig = request.headers.get("X-Conductor-Signature", "")
        canonical = "\n".join((request.method, request.path_qs, ts, nonce, hashlib.sha256(body).hexdigest()))
        if not sig or not hmac.compare_digest(_sign(self.key, canonical), sig):
            return self._respond(401, {"error": "invalid_signature"}, nonce or None)
        now = int(time.time()) + self.clock_offset
        if abs(now - int(ts)) > 300:
            return self._respond(401, {"error": "clock_skew", "server_time": now}, nonce)
        if nonce in self.nonces:
            return self._respond(401, {"error": "replayed_nonce"}, nonce)
        self.nonces.add(nonce)

        if request.method == "GET" and request.path == "/api/v1/status":
            return self._respond(200, self.status, nonce)
        if request.method == "GET" and request.path == "/api/v1/screenshot":
            self.screenshot_calls += 1
            if self.screenshot_error:
                return self._respond(409, {"error": self.screenshot_error}, nonce)
            return self._respond(200, {"session": 1, "user": "anna", "format": "jpeg", "width": 1, "height": 1,
                                       "data": JPEG_B64}, nonce)
        if request.method == "POST" and request.path == "/api/v1/power":
            req = json.loads(decrypt(self.enc_key, body))
            self.power_calls.append(req)
            running = {p["name"].lower() for p in self.status["processes"]}
            waiting = [n for n in req.get("wait_for", []) if n in running]
            if req["action"] in ("shutdown", "restart"):
                self.status["shutdown"] = {
                    "pending": True, "action": req["action"], "force": req.get("force", False),
                    "phase": "waiting_for_programs" if waiting else "scheduled",
                    "at": None if waiting else "2026-12-03T18:00:00Z",
                    "waiting_for": waiting, "wait_until": None,
                }
            elif req["action"] == "abort":
                self.status["shutdown"] = copy.deepcopy(STATUS["shutdown"])
            else:
                return self._respond(400, {"error": "invalid_action"}, nonce)
            return self._respond(200, {"ok": True, "shutdown": self.status["shutdown"]}, nonce)
        return self._respond(404, {"error": "not_found"}, nonce)
