"""Sanity tests for the FakeOctoPrint fixture itself."""
import aiohttp
import pytest

from tests.fixtures.fake_octoprint import FakeOctoPrint


@pytest.mark.asyncio
async def test_fake_octoprint_serves_version_without_auth():
    fake = FakeOctoPrint()
    async with fake.serving() as port:
        async with aiohttp.ClientSession() as s:
            async with s.get(f"http://127.0.0.1:{port}/api/version") as r:
                assert r.status == 200
                data = await r.json()
                assert "1.10.2-mock" in data["server"]


@pytest.mark.asyncio
async def test_fake_octoprint_printer_requires_api_key():
    fake = FakeOctoPrint()
    async with fake.serving() as port:
        async with aiohttp.ClientSession() as s:
            # No auth → 401
            async with s.get(f"http://127.0.0.1:{port}/api/printer") as r:
                assert r.status == 401
            # With auth → 200
            async with s.get(
                f"http://127.0.0.1:{port}/api/printer",
                headers={"X-Api-Key": "test-api-key"},
            ) as r:
                assert r.status == 200
                data = await r.json()
                assert data["state"]["text"] == "Operational"
