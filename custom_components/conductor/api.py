"""HTTP client for the Conductor Agent.

Kept free of Home Assistant imports so it can be used on its own (tests, CI).

Requests and responses are signed with HMAC-SHA256 using the shared key, and all bodies
are encrypted with AES-256-CBC (encrypt-then-MAC). See windows/HttpApi.cs for the format.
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
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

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


def encryption_key(key: str) -> bytes:
    return hmac.new(key.encode("utf-8"), b"conductor-encryption-v1", hashlib.sha256).digest()


def encrypt(enc_key: bytes, plain: bytes) -> bytes:
    iv = secrets.token_bytes(16)
    padder = padding.PKCS7(128).padder()
    data = padder.update(plain) + padder.finalize()
    encryptor = Cipher(algorithms.AES(enc_key), modes.CBC(iv)).encryptor()
    return iv + encryptor.update(data) + encryptor.finalize()


def decrypt(enc_key: bytes, data: bytes) -> bytes:
    if len(data) < 32 or len(data) % 16:
        raise ValueError("invalid encrypted body")
    decryptor = Cipher(algorithms.AES(enc_key), modes.CBC(data[:16])).decryptor()
    padded = decryptor.update(data[16:]) + decryptor.finalize()
    unpadder = padding.PKCS7(128).unpadder()
    return unpadder.update(padded) + unpadder.finalize()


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
        self._enc_key = encryption_key(key)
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
        wait_for: list[str] | None = None,
        max_wait: int = 0,
    ) -> dict[str, Any]:
        """Shut down, restart or abort. action: shutdown | restart | abort.

        wait_for: process names; the shutdown is held back while one of them runs.
        max_wait: seconds to wait for them at most (0 = no limit).
        """
        payload: dict[str, Any] = {"action": action, "delay": int(delay), "force": bool(force)}
        if message:
            payload["message"] = message
        if wait_for:
            payload["wait_for"] = list(wait_for)
            payload["max_wait"] = int(max_wait)
        return await self._request("POST", "/api/v1/power", payload)

    async def screenshot(self, max_width: int = 1280, quality: int = 70) -> dict[str, Any]:
        """Screenshot of the main monitor; 'data' holds the JPEG as base64."""
        return await self._request(
            "GET", f"/api/v1/screenshot?max_width={int(max_width)}&quality={int(quality)}", timeout=20
        )

    async def _request(
        self, method: str, path: str, payload: Any = None, timeout: float | None = None
    ) -> dict[str, Any]:
        body = b"" if payload is None else encrypt(self._enc_key, json.dumps(payload).encode("utf-8"))
        timestamp = str(int(time.time()))
        nonce = secrets.token_hex(16)
        headers = {
            "X-Conductor-Timestamp": timestamp,
            "X-Conductor-Nonce": nonce,
            "X-Conductor-Signature": sign(self._key, request_canonical(method, path, timestamp, nonce, body)),
        }
        if payload is not None:
            headers["Content-Type"] = "application/octet-stream"

        try:
            async with self._session.request(
                method,
                self.base_url + path,
                data=body or None,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=timeout) if timeout else self._timeout,
            ) as resp:
                raw = await resp.read()
                status = resp.status
                signature = resp.headers.get("X-Conductor-Signature")
                encrypted = resp.headers.get("X-Conductor-Encrypted") == "1"
        except (TimeoutError, aiohttp.ClientError, OSError) as err:
            raise ConductorConnectionError(str(err) or type(err).__name__) from err

        if status == 401:
            data = _parse(raw)
            raise ConductorAuthError(str(data.get("error", "unauthorized")), data.get("server_time"))

        expected = sign(self._key, response_canonical(nonce, status, raw))
        if not signature or not hmac.compare_digest(expected, signature.lower()):
            raise ConductorAuthError("invalid_response_signature")
        if not encrypted:
            raise ConductorAuthError("unencrypted_response")
        try:
            data = _parse(decrypt(self._enc_key, raw))
        except ValueError as err:
            raise ConductorAuthError("invalid_response_body") from err

        if status != 200:
            raise ConductorResponseError(status, str(data.get("error", "error")), data.get("message"))
        return data


def _parse(raw: bytes) -> dict[str, Any]:
    try:
        data = json.loads(raw.decode("utf-8")) if raw else {}
    except (ValueError, UnicodeDecodeError):
        return {}
    return data if isinstance(data, dict) else {}
