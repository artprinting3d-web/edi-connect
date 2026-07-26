"""Tests for GET /discover endpoint."""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

from printerp_bridge import web as web_mod
from printerp_bridge.discovery import DiscoveredPrinter


async def make_client(aiohttp_client, on_pair=None):
    app = await web_mod.create_app(on_pair_submit=on_pair or AsyncMock())
    return await aiohttp_client(app)


async def test_discover_returns_empty_list_when_no_printers(aiohttp_client):
    c = await make_client(aiohttp_client)
    with patch("printerp_bridge.web.discover_all", new=AsyncMock(return_value=[])):
        resp = await c.get("/discover")
    assert resp.status == 200
    data = await resp.json()
    assert data == []


async def test_discover_returns_found_printers(aiohttp_client):
    fakes = [
        DiscoveredPrinter(
            service_name="Voron._moonraker._tcp.local.",
            service_type="_moonraker._tcp.local.",
            adapter="moonraker",
            name="Voron",
            host="192.168.1.50",
            port=7125,
            properties={"version": "0.9.3"},
        ),
        DiscoveredPrinter(
            service_name="K1._moonraker._tcp.local.",
            service_type="_moonraker._tcp.local.",
            adapter="moonraker",
            name="K1",
            host="192.168.1.51",
            port=7125,
        ),
    ]
    c = await make_client(aiohttp_client)
    with patch("printerp_bridge.web.discover_all", new=AsyncMock(return_value=fakes)):
        resp = await c.get("/discover")
    assert resp.status == 200
    data = await resp.json()
    assert len(data) == 2
    assert data[0]["adapter"] == "moonraker"
    assert data[0]["host"] == "192.168.1.50"
    assert data[1]["name"] == "K1"


async def test_discover_respects_timeout_query_param(aiohttp_client):
    captured = {}

    async def fake_discover(timeout_s):
        captured["timeout_s"] = timeout_s
        return []

    c = await make_client(aiohttp_client)
    with patch("printerp_bridge.web.discover_all", side_effect=fake_discover):
        await c.get("/discover?timeout=1.5")
    assert captured["timeout_s"] == 1.5
