"""Tests for printer management routes on the local web UI."""
import shutil
from unittest.mock import AsyncMock

import pytest

from printerp_bridge import config as cfg
from printerp_bridge import web as web_mod


@pytest.fixture
def temp_config_dir(monkeypatch, tmp_path):
    test_dir = tmp_path / "bridge_cfg"
    monkeypatch.setattr(cfg, "CONFIG_DIR", test_dir)
    monkeypatch.setattr(cfg, "CONFIG_PATH", test_dir / "config.toml")
    yield
    if test_dir.exists():
        shutil.rmtree(test_dir)


async def make_client(aiohttp_client, on_pair=None, on_printer_added=None):
    app = await web_mod.create_app(
        on_pair_submit=on_pair or AsyncMock(),
        on_printer_added=on_printer_added,
    )
    return await aiohttp_client(app)


async def test_get_printers_empty_initially(aiohttp_client, temp_config_dir):
    c = await make_client(aiohttp_client)
    resp = await c.get("/printers")
    assert resp.status == 200
    data = await resp.json()
    assert data == []


async def test_post_printers_adds_a_printer(aiohttp_client, temp_config_dir):
    on_added = AsyncMock()
    c = await make_client(aiohttp_client, on_printer_added=on_added)

    resp = await c.post(
        "/printers",
        json={
            "name": "Voron 2.4",
            "adapter": "moonraker",
            "host": "192.168.1.50",
            "port": 7125,
        },
    )
    assert resp.status == 201, await resp.text()
    data = await resp.json()
    assert data["name"] == "Voron 2.4"
    assert data["adapter"] == "moonraker"
    assert data["host"] == "192.168.1.50"
    assert data["port"] == 7125
    assert "id" in data

    # Hook for orchestrator to spawn adapter task was called
    on_added.assert_awaited_once()


async def test_post_printers_invalid_adapter_returns_400(aiohttp_client, temp_config_dir):
    c = await make_client(aiohttp_client)
    resp = await c.post(
        "/printers",
        json={"name": "X", "adapter": "brother-fax", "host": "h", "port": 80},
    )
    assert resp.status == 400


async def test_post_printers_missing_fields_returns_400(aiohttp_client, temp_config_dir):
    c = await make_client(aiohttp_client)
    for bad in (
        {"adapter": "moonraker", "host": "h", "port": 7125},  # no name
        {"name": "X", "host": "h", "port": 7125},              # no adapter
        {"name": "X", "adapter": "moonraker", "port": 7125},   # no host
        {"name": "X", "adapter": "moonraker", "host": "h"},    # no port
    ):
        resp = await c.post("/printers", json=bad)
        assert resp.status == 400, f"bad payload {bad!r} returned {resp.status}"


async def test_delete_printer_removes_it(aiohttp_client, temp_config_dir):
    c = await make_client(aiohttp_client)
    # First, add one
    resp = await c.post("/printers", json={"name": "X", "adapter": "moonraker", "host": "h", "port": 7125})
    pid = (await resp.json())["id"]

    # Delete
    resp = await c.delete(f"/printers/{pid}")
    assert resp.status == 200

    # Verify gone
    resp = await c.get("/printers")
    assert (await resp.json()) == []


async def test_origin_guard_blocks_cross_origin_add(aiohttp_client, temp_config_dir):
    c = await make_client(aiohttp_client)
    resp = await c.post(
        "/printers",
        json={"name": "X", "adapter": "moonraker", "host": "h", "port": 7125},
        headers={"Origin": "http://evil.example"},
    )
    assert resp.status == 403


async def test_post_from_discovery_adds_printer(aiohttp_client, temp_config_dir):
    """Add printer from a discovered device payload — no need for separate scan."""
    on_added = AsyncMock()
    c = await make_client(aiohttp_client, on_printer_added=on_added)

    resp = await c.post(
        "/printers/from_discovery",
        json={
            "name": "Voron 2.4",
            "adapter": "moonraker",
            "host": "192.168.1.50",
            "port": 7125,
        },
    )
    assert resp.status == 201, await resp.text()
    data = await resp.json()
    assert data["name"] == "Voron 2.4"
    assert data["adapter"] == "moonraker"
    on_added.assert_awaited_once()


async def test_post_from_discovery_rejects_unknown_adapter(aiohttp_client, temp_config_dir):
    c = await make_client(aiohttp_client)
    resp = await c.post(
        "/printers/from_discovery",
        json={"name": "X", "adapter": "weird-fax-machine", "host": "h", "port": 80},
    )
    assert resp.status == 400


async def test_origin_guard_blocks_cross_origin_from_discovery(aiohttp_client, temp_config_dir):
    c = await make_client(aiohttp_client)
    resp = await c.post(
        "/printers/from_discovery",
        json={"name": "X", "adapter": "moonraker", "host": "h", "port": 7125},
        headers={"Origin": "http://evil.example"},
    )
    assert resp.status == 403
