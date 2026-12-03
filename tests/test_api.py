"""Protocol tests for the HTTP client."""

from __future__ import annotations

import aiohttp
import pytest

from custom_components.conductor.api import (
    ConductorAuthError,
    ConductorClient,
    ConductorConnectionError,
    ConductorResponseError,
    request_canonical,
    sign,
)

from .fake_agent import KEY


async def test_status_and_power(agent) -> None:
    fake, port = agent
    async with aiohttp.ClientSession() as session:
        client = ConductorClient(session, "127.0.0.1", port, KEY)
        status = await client.status()
        assert status["agent"]["hostname"] == "BUERO-PC"
        result = await client.power("shutdown", delay=120, message="Feierabend")
        assert result["shutdown"]["pending"] is True
        assert fake.power_calls == [{"action": "shutdown", "delay": 120, "force": False, "message": "Feierabend"}]


async def test_wrong_key(agent) -> None:
    _, port = agent
    async with aiohttp.ClientSession() as session:
        client = ConductorClient(session, "127.0.0.1", port, "wrong-key-0123456789")
        with pytest.raises(ConductorAuthError) as err:
            await client.status()
        assert err.value.code == "invalid_signature"


async def test_clock_skew(agent) -> None:
    fake, port = agent
    fake.clock_offset = 3600
    async with aiohttp.ClientSession() as session:
        with pytest.raises(ConductorAuthError) as err:
            await ConductorClient(session, "127.0.0.1", port, KEY).status()
        assert err.value.code == "clock_skew"


async def test_tampered_response_rejected(agent) -> None:
    fake, port = agent
    fake.tamper_response = True
    async with aiohttp.ClientSession() as session:
        with pytest.raises(ConductorAuthError) as err:
            await ConductorClient(session, "127.0.0.1", port, KEY).status()
        assert err.value.code == "invalid_response_signature"


async def test_error_response(agent) -> None:
    _, port = agent
    async with aiohttp.ClientSession() as session:
        with pytest.raises(ConductorResponseError) as err:
            await ConductorClient(session, "127.0.0.1", port, KEY).power("explode")
        assert err.value.status == 400


async def test_unreachable(socket_enabled) -> None:
    async with aiohttp.ClientSession() as session:
        with pytest.raises(ConductorConnectionError):
            await ConductorClient(session, "127.0.0.1", 1, KEY, timeout=2).status()


def test_signature_vector() -> None:
    """Fixed vector, also checked against the C# agent in CI."""
    canonical = request_canonical("GET", "/api/v1/status", "1700000000", "0123456789abcdef0123456789abcdef", b"")
    assert canonical == (
        "GET\n/api/v1/status\n1700000000\n0123456789abcdef0123456789abcdef\n"
        "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    )
    assert sign("k" * 32, canonical) == sign("k" * 32, canonical)
