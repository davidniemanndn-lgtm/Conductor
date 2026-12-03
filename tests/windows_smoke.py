"""End-to-end check against the real agent installed on Windows (used in CI).

Usage: python tests/windows_smoke.py <key> [port]
"""

from __future__ import annotations

import asyncio
import json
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
            check(resp.status == 200 and (await resp.text()).startswith("Conductor Agent"), "unsigned hello")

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
