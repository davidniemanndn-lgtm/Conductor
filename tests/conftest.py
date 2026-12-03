"""Fixtures for Conductor tests."""

from __future__ import annotations

from collections.abc import AsyncGenerator

import pytest
from aiohttp.test_utils import TestServer

from .fake_agent import FakeAgent


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Load custom_components/ in every test."""
    return


@pytest.fixture
async def agent(socket_enabled) -> AsyncGenerator[tuple[FakeAgent, int]]:
    """Run a fake agent on a free local port."""
    fake = FakeAgent()
    server = TestServer(fake.app, host="127.0.0.1")
    await server.start_server()
    try:
        yield fake, server.port
    finally:
        await server.close()
