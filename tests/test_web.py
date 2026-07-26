from unittest.mock import AsyncMock

import pytest

from printerp_bridge import web as web_mod


@pytest.fixture
def patch_state(monkeypatch):
    """Default state: unpaired, MQTT disconnected."""
    monkeypatch.setattr(web_mod, "_is_paired", lambda: False)


async def make_client(aiohttp_client, on_pair, status_provider=None):
    app = await web_mod.create_app(on_pair_submit=on_pair, status_provider=status_provider)
    return await aiohttp_client(app)


async def test_get_root_unpaired_returns_pair_form(aiohttp_client, patch_state):
    c = await make_client(aiohttp_client, AsyncMock())
    resp = await c.get("/")
    assert resp.status == 200
    assert resp.content_type == "text/html"
    body = await resp.text()
    assert "PrintERP Bridge" in body
    assert "Enter the 6-digit pairing code" in body
    assert 'pattern="\\d{6}"' in body or 'pattern="\d{6}"' in body


async def test_get_root_paired_shows_status(aiohttp_client, monkeypatch):
    monkeypatch.setattr(web_mod, "_is_paired", lambda: True)
    c = await make_client(
        aiohttp_client,
        AsyncMock(),
        status_provider=lambda: {"paired": True, "bridge_id": 7, "owner_user_id": 42, "mqtt_connected": True},
    )
    resp = await c.get("/")
    assert resp.status == 200
    body = await resp.text()
    # Should mention "paired" and include the bridge_id
    assert "paired" in body.lower()


async def test_post_pair_valid_code_calls_handler(aiohttp_client, patch_state):
    on_pair = AsyncMock(return_value={"bridge_id": 7, "owner_user_id": 42})
    c = await make_client(aiohttp_client, on_pair)

    resp = await c.post("/pair", json={"code": "123456"})
    assert resp.status == 200
    data = await resp.json()
    assert data["bridge_id"] == 7
    on_pair.assert_awaited_once_with("123456")


async def test_post_pair_invalid_format_returns_400(aiohttp_client, patch_state):
    on_pair = AsyncMock()
    c = await make_client(aiohttp_client, on_pair)

    for bad in ("abc", "12345", "1234567", "", "  "):
        resp = await c.post("/pair", json={"code": bad})
        assert resp.status == 400, f"expected 400 for code={bad!r}, got {resp.status}"
    on_pair.assert_not_awaited()


async def test_post_pair_handler_raises_returns_400_with_message(aiohttp_client, patch_state):
    on_pair = AsyncMock(side_effect=ValueError("Pairing code expired"))
    c = await make_client(aiohttp_client, on_pair)

    resp = await c.post("/pair", json={"code": "123456"})
    assert resp.status == 400
    data = await resp.json()
    assert "expired" in data["error"].lower()


async def test_post_pair_non_json_body_returns_400(aiohttp_client, patch_state):
    on_pair = AsyncMock()
    c = await make_client(aiohttp_client, on_pair)
    resp = await c.post("/pair", data="not-json")
    assert resp.status == 400


async def test_get_status_returns_json(aiohttp_client, patch_state):
    c = await make_client(
        aiohttp_client,
        AsyncMock(),
        status_provider=lambda: {"paired": False, "bridge_id": None, "owner_user_id": None, "mqtt_connected": False},
    )
    resp = await c.get("/status")
    assert resp.status == 200
    assert resp.content_type == "application/json"
    data = await resp.json()
    assert data["paired"] is False
    assert data["mqtt_connected"] is False


async def test_post_reset_calls_config_reset(aiohttp_client, patch_state, monkeypatch):
    reset_called = []
    monkeypatch.setattr(
        "printerp_bridge.config.reset",
        lambda: reset_called.append(True),
    )
    c = await make_client(aiohttp_client, AsyncMock())
    resp = await c.post("/reset")
    assert resp.status == 200
    data = await resp.json()
    assert data["ok"] is True
    assert len(reset_called) == 1


# --- Origin guard tests (BLOCKER 1) ------------------------------------------

async def test_post_pair_with_evil_origin_returns_403(aiohttp_client, patch_state):
    """Browser cross-origin POST must be rejected."""
    on_pair = AsyncMock(return_value={"bridge_id": 1, "owner_user_id": 1})
    c = await make_client(aiohttp_client, on_pair)
    resp = await c.post("/pair", json={"code": "123456"}, headers={"Origin": "http://evil.example"})
    assert resp.status == 403
    data = await resp.json()
    assert "cross-origin" in data["error"]
    on_pair.assert_not_awaited()


async def test_post_pair_with_localhost_origin_passes(aiohttp_client, patch_state):
    """Same-origin POST from 127.0.0.1:7770 must be allowed."""
    on_pair = AsyncMock(return_value={"bridge_id": 7, "owner_user_id": 42})
    c = await make_client(aiohttp_client, on_pair)
    resp = await c.post("/pair", json={"code": "123456"}, headers={"Origin": "http://127.0.0.1:7770"})
    assert resp.status == 200


async def test_post_reset_with_evil_origin_returns_403(aiohttp_client, patch_state):
    """Cross-origin /reset must also be blocked."""
    c = await make_client(aiohttp_client, AsyncMock())
    resp = await c.post("/reset", headers={"Origin": "http://evil.example"})
    assert resp.status == 403


async def test_post_pair_no_origin_header_passes(aiohttp_client, patch_state):
    """curl / CLI requests with no Origin header must pass through."""
    on_pair = AsyncMock(return_value={"bridge_id": 7, "owner_user_id": 42})
    c = await make_client(aiohttp_client, on_pair)
    resp = await c.post("/pair", json={"code": "123456"})
    assert resp.status == 200


# --- Host header / DNS-rebind guard tests (IMPORTANT 3) ----------------------

async def test_origin_guard_rejects_non_loopback_host(aiohttp_client, patch_state):
    """GET with a non-loopback Host header must be rejected (DNS rebind defense)."""
    on_pair = AsyncMock()
    c = await make_client(aiohttp_client, on_pair)
    resp = await c.get("/status", headers={"Host": "evil.example.com"})
    assert resp.status == 403
    data = await resp.json()
    assert "non-loopback" in data["error"]


async def test_origin_guard_allows_loopback_host(aiohttp_client, patch_state):
    """GET with an explicit loopback Host must be allowed."""
    on_pair = AsyncMock()
    c = await make_client(aiohttp_client, on_pair)
    resp = await c.get("/status", headers={"Host": "127.0.0.1:7770"})
    assert resp.status == 200


# --- CORS exposure on the device API (camera / SD) ----------------------------
# The Plex-style https site (bridge.edufacturing.com:7771 -> 127.0.0.1) made the
# bridge reachable from ANY page the user has open. A blanket
# Access-Control-Allow-Origin: * would therefore let a hostile page read the SD
# listing and pull the workshop camera into a canvas. Only the allow-listed
# slicer origins may read these responses.

async def test_status_does_not_expose_itself_to_foreign_origins(aiohttp_client, patch_state):
    c = await make_client(aiohttp_client, AsyncMock())
    resp = await c.get("/status", headers={"Origin": "https://evil.example"})
    assert resp.status == 200
    assert "Access-Control-Allow-Origin" not in resp.headers


async def test_status_echoes_allowlisted_slicer_origin(aiohttp_client, patch_state):
    c = await make_client(aiohttp_client, AsyncMock())
    resp = await c.get("/status", headers={"Origin": "https://slicer.edufacturing.com"})
    assert resp.status == 200
    assert resp.headers["Access-Control-Allow-Origin"] == "https://slicer.edufacturing.com"
    assert resp.headers["Vary"] == "Origin"


async def test_sdcard_denies_read_to_foreign_origin(aiohttp_client, patch_state):
    c = await make_client(aiohttp_client, AsyncMock())
    resp = await c.get("/api/printers/123/sdcard", headers={"Origin": "https://evil.example"})
    # 404 (no such printer in this test app) is fine — the header is the point.
    assert "Access-Control-Allow-Origin" not in resp.headers


async def test_camera_denies_read_to_foreign_origin(aiohttp_client, patch_state):
    c = await make_client(aiohttp_client, AsyncMock())
    resp = await c.get("/api/printers/123/camera.mjpeg", headers={"Origin": "https://evil.example"})
    assert "Access-Control-Allow-Origin" not in resp.headers


async def test_preflight_only_answers_allowlisted_origins(aiohttp_client, patch_state):
    c = await make_client(aiohttp_client, AsyncMock())
    evil = await c.options("/api/printers/123/sdcard", headers={"Origin": "https://evil.example"})
    assert evil.status == 204
    assert "Access-Control-Allow-Origin" not in evil.headers

    good = await c.options("/api/printers/123/sdcard", headers={"Origin": "https://slicer.edufacturing.com"})
    assert good.status == 204
    assert good.headers["Access-Control-Allow-Origin"] == "https://slicer.edufacturing.com"
    # Private-Network-Access preflight must still be answered or Chrome blocks
    # the hosted slicer from reaching this private-network bridge at all.
    assert good.headers["Access-Control-Allow-Private-Network"] == "true"
