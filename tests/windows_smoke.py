"""End-to-end check against the real agent installed on Windows (used in CI).

Usage: python tests/windows_smoke.py <key> [port]
"""

from __future__ import annotations

import asyncio
import base64
import json
import subprocess
import pathlib
import sys
import time

import aiohttp

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "conductor"))
from api import (  # noqa: E402
    ConductorAuthError,
    ConductorClient,
    ConductorResponseError,
    request_canonical,
    sign,
)


def check(condition: bool, message: str) -> None:
    print(("OK   " if condition else "FAIL ") + message)
    if not condition:
        raise SystemExit(1)


async def main(key: str, port: int) -> None:
    async with aiohttp.ClientSession() as session:
        client = ConductorClient(session, "127.0.0.1", port, key)

        async with session.get(f"http://127.0.0.1:{port}/") as resp:
            text = await resp.text()
            check(resp.status == 200 and text.strip() == "Conductor Agent", "unsigned hello without version")

        # Raw response must be encrypted (no plain JSON on the wire)
        ts, nonce = str(int(time.time())), "rawcheck0123456789ab"
        headers = {
            "X-Conductor-Timestamp": ts,
            "X-Conductor-Nonce": nonce,
            "X-Conductor-Signature": sign(key, request_canonical("GET", "/api/v1/status", ts, nonce, b"")),
        }
        async with session.get(f"http://127.0.0.1:{port}/api/v1/status", headers=headers) as resp:
            raw = await resp.read()
            check(resp.headers.get("X-Conductor-Encrypted") == "1" and b"machine_id" not in raw, "body is encrypted")

        status = await client.status()
        print(json.dumps(status, indent=2, ensure_ascii=False)[:6000])
        for k in ("agent", "os", "uptime_seconds", "memory", "disks", "network", "sessions", "windows",
                  "processes", "rdp", "shutdown"):
            check(k in status, f"status has '{k}'")
        check(len(status["agent"]["machine_id"]) > 8, "machine id present")
        check(status["os"]["name"].startswith("Windows"), f"OS name: {status['os']['name']}")
        check(status["memory"]["total"] > 0, "memory total")
        check(any(d["name"] == "C:" for d in status["disks"]), "disk C: listed")
        check(len(status["processes"]) > 0, "processes listed")

        await asyncio.sleep(2.5)
        status = await client.status()
        check(status["cpu_percent"] is not None, f"cpu percent: {status['cpu_percent']}")

        for _ in range(30):
            if status.get("hardware"):
                break
            await asyncio.sleep(1)
            status = await client.status()
        hw = status.get("hardware") or {}
        print("Hardware:", json.dumps(hw, indent=2))
        check(bool(hw.get("cpu")) and bool(hw["cpu"][0].get("name")), "hardware: CPU name")
        check((hw.get("memory") or {}).get("total", 0) > 0, "hardware: memory modules")

        # Screenshot through the helper's command pipe
        for _ in range(20):
            if any(s.get("screen") for s in status["sessions"]):
                break
            await asyncio.sleep(1)
            status = await client.status()
        check(any(s.get("screen") for s in status["sessions"]), "helper command connection present")
        shot = await client.screenshot(max_width=800)
        jpeg = base64.b64decode(shot["data"])
        check(jpeg[:2] == b"\xff\xd8" and shot["width"] <= 800, f"screenshot {shot['width']}x{shot['height']}, {len(jpeg)} bytes")
        pathlib.Path("screenshot.jpg").write_bytes(jpeg)

        try:
            await ConductorClient(session, "127.0.0.1", port, "wrong-key-0123456789").status()
            check(False, "wrong key rejected")
        except ConductorAuthError as err:
            check(err.code == "invalid_signature", "wrong key rejected")

        try:
            await client._request("GET", "/api/v1/unknown")
            check(False, "unknown path")
        except ConductorResponseError as err:
            check(err.status == 404, "signed 404 for unknown path")

        # Replay: send the very same signed request twice.
        ts, nonce = str(int(time.time())), "replay0123456789abcdef"
        headers = {
            "X-Conductor-Timestamp": ts,
            "X-Conductor-Nonce": nonce,
            "X-Conductor-Signature": sign(key, request_canonical("GET", "/api/v1/status", ts, nonce, b"")),
        }
        url = f"http://127.0.0.1:{port}/api/v1/status"
        async with session.get(url, headers=headers) as first:
            check(first.status == 200, "first request accepted")
        async with session.get(url, headers=headers) as second:
            body = await second.json()
            check(second.status == 401 and body.get("error") == "replayed_nonce", "replayed request rejected")

        # Old timestamp
        ts = str(int(time.time()) - 3600)
        headers = {
            "X-Conductor-Timestamp": ts,
            "X-Conductor-Nonce": "skew0123456789abcdef",
            "X-Conductor-Signature": sign(key, request_canonical("GET", "/api/v1/status", ts, "skew0123456789abcdef", b"")),
        }
        async with session.get(url, headers=headers) as resp:
            body = await resp.json()
            check(resp.status == 401 and body.get("error") == "clock_skew", "old timestamp rejected")

        # Shutdown waits for a watched program
        notepad = subprocess.Popen(["notepad.exe"])
        await asyncio.sleep(2)
        result = await client.power("shutdown", delay=3600, wait_for=["Notepad.exe"], max_wait=0)
        sd = result["shutdown"]
        check(sd["phase"] == "waiting_for_programs" and sd["waiting_for"] == ["notepad"], f"shutdown waits: {sd}")
        notepad.kill()
        await asyncio.sleep(7)
        sd = (await client.status())["shutdown"]
        check(sd["phase"] == "scheduled" and sd["at"], f"shutdown scheduled after program closed: {sd}")
        result = await client.power("abort")
        check(result["shutdown"]["pending"] is False, "aborted")

        # Shutdown far in the future, then abort right away.
        result = await client.power("shutdown", delay=3600, message="Conductor CI test")
        check(result["shutdown"]["pending"] is True, "shutdown scheduled")
        result = await client.power("abort")
        check(result["shutdown"]["pending"] is False, "shutdown aborted")
        result = await client.power("abort")
        check(result["ok"] is True, "abort without pending shutdown is fine")

        print("Sessions:", status["sessions"])
        print("Windows reported by helper:", len(status["windows"]))


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 8765))
