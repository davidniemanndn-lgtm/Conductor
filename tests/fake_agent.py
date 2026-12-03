"""A stand-in for the Windows agent that implements the same signed protocol."""

from __future__ import annotations

import copy
import hashlib
import hmac
import json
import time
from typing import Any

from aiohttp import web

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
    "shutdown": {"pending": False, "action": None, "at": None, "force": False},
}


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
        self.app = web.Application()
        self.app.router.add_route("*", "/{tail:.*}", self.handle)

    def _respond(self, status: int, payload: dict[str, Any], nonce: str | None) -> web.Response:
        body = json.dumps(payload).encode()
        headers = {}
        if nonce:
            sig = _sign(self.key, "\n".join(("response", nonce, str(status), hashlib.sha256(body).hexdigest())))
            headers["X-Conductor-Signature"] = sig
        if self.tamper_response:
            body = body.replace(b"anna", b"evil")
        return web.Response(status=status, body=body, headers=headers, content_type="application/json")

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
        if request.method == "POST" and request.path == "/api/v1/power":
            req = json.loads(body)
            self.power_calls.append(req)
            if req["action"] in ("shutdown", "restart"):
                self.status["shutdown"] = {"pending": True, "action": req["action"], "at": "2026-12-03T18:00:00Z",
                                           "force": req.get("force", False)}
            elif req["action"] == "abort":
                self.status["shutdown"] = {"pending": False, "action": None, "at": None, "force": False}
            else:
                return self._respond(400, {"error": "invalid_action"}, nonce)
            return self._respond(200, {"ok": True, "shutdown": self.status["shutdown"]}, nonce)
        return self._respond(404, {"error": "not_found"}, nonce)
