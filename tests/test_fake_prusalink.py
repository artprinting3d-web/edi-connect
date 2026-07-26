"""Sanity tests for FakePrusalink fixture itself."""
from __future__ import annotations

import aiohttp
import pytest

from tests.fixtures.fake_prusalink import FakePrusalink


@pytest.mark.asyncio
async def test_fake_prusalink_serves_version():
    fake = FakePrusalink()
    async with fake.serving() as port:
        async with aiohttp.ClientSession() as s:
            async with s.get(f"http://127.0.0.1:{port}/api/version") as r:
                assert r.status == 200
                data = await r.json()
                assert data["server"] == "2.1.4-mock"


@pytest.mark.asyncio
async def test_fake_prusalink_status_requires_api_key():
    fake = FakePrusalink()
    async with fake.serving() as port:
        async with aiohttp.ClientSession() as s:
            # No auth → 401
            async with s.get(f"http://127.0.0.1:{port}/api/v1/status") as r:
                assert r.status == 401
            # With correct auth → 200
            async with s.get(
                f"http://127.0.0.1:{port}/api/v1/status",
                headers={"X-Api-Key": "test-api-key"},
            ) as r:
                assert r.status == 200
                data = await r.json()
                assert data["printer"]["state"] == "IDLE"
