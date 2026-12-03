"""HTTP client for the Conductor Agent.

Kept free of Home Assistant imports so it can be used on its own (tests, CI).

Requests and responses are signed with HMAC-SHA256 using the shared key. The traffic
itself is not encrypted.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import secrets
import time
from typing import Any

import aiohttp

DEFAULT_PORT = 8765
DEFAULT_TIMEOUT = 8


class ConductorError(Exception):
    """Base error."""


class ConductorConnectionError(ConductorError):
    """The agent could not be reached."""


class ConductorAuthError(ConductorError):
    """The agent rejected the key, or a response was not signed with it."""

    def __init__(self, code: str, server_time: int | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.server_time = server_time


class ConductorResponseError(ConductorError):
    """The agent answered with an error."""

    def __init__(self, status: int, code: str, message: str | None = None) -> None:
        super().__init__(f"{status} {code}: {message or ''}".strip())
        self.status = status
        self.code = code


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sign(key: str, canonical: str) -> str:
    """Return the hex HMAC-SHA256 of a canonical string."""
    return hmac.new(key.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256).hexdigest()


def request_canonical(method: str, path: str, timestamp: str, nonce: str, body: bytes) -> str:
    return "\n".join((method, path, timestamp, nonce, _sha256_hex(body)))


def response_canonical(nonce: str, status: int, body: bytes) -> str:
    return "\n".join(("response", nonce, str(status), _sha256_hex(body)))


class ConductorClient:
    """Talks to one Conductor Agent."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        port: int,
        key: str,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        self._session = session
        self._host = host
        self._port = port
        self._key = key
        self._timeout = aiohttp.ClientTimeout(total=timeout)

    @property
    def base_url(self) -> str:
        host = f"[{self._host}]" if ":" in self._host else self._host
        return f"http://{host}:{self._port}"

    async def status(self) -> dict[str, Any]:
        """Return the full status document."""
        return await self._request("GET", "/api/v1/status")

    async def power(
        self,
        action: str,
        delay: int = 0,
        message: str | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Shut down, restart or abort. action: shutdown | restart | abort."""
        payload: dict[str, Any] = {"action": action, "delay": int(delay), "force": bool(force)}
        if message:
            payload["message"] = message
        return await self._request("POST", "/api/v1/power", payload)

    async def _request(self, method: str, path: str, payload: Any = None) -> dict[str, Any]:
        body = b"" if payload is None else json.dumps(payload).encode("utf-8")
        timestamp = str(int(time.time()))
        nonce = secrets.token_hex(16)
        headers = {
            "X-Conductor-Timestamp": timestamp,
            "X-Conductor-Nonce": nonce,
            "X-Conductor-Signature": sign(self._key, request_canonical(method, path, timestamp, nonce, body)),
        }
        if payload is not None:
            headers["Content-Type"] = "application/json"

        try:
            async with self._session.request(
                method, self.base_url + path, data=body or None, headers=headers, timeout=self._timeout
            ) as resp:
                raw = await resp.read()
                status = resp.status
                signature = resp.headers.get("X-Conductor-Signature")
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as err:
            raise ConductorConnectionError(str(err) or type(err).__name__) from err

        data = _parse(raw)
        if status == 401:
            raise ConductorAuthError(str(data.get("error", "unauthorized")), data.get("server_time"))

        expected = sign(self._key, response_canonical(nonce, status, raw))
        if not signature or not hmac.compare_digest(expected, signature.lower()):
            raise ConductorAuthError("invalid_response_signature")

        if status != 200:
            raise ConductorResponseError(status, str(data.get("error", "error")), data.get("message"))
        return data


def _parse(raw: bytes) -> dict[str, Any]:
    try:
        data = json.loads(raw.decode("utf-8")) if raw else {}
    except (ValueError, UnicodeDecodeError):
        return {}
    return data if isinstance(data, dict) else {}
