import aiohttp
import pytest

from tests.fixtures.fake_moonraker import FakeMoonraker


@pytest.mark.asyncio
async def test_fake_serves_printer_info():
    fake = FakeMoonraker()
    async with fake.serving() as port:
        async with aiohttp.ClientSession() as s:
            async with s.get(f"http://127.0.0.1:{port}/printer/info") as r:
                assert r.status == 200
                data = await r.json()
                assert data["result"]["state"] == "ready"


@pytest.mark.asyncio
async def test_fake_ws_responds_to_subscribe():
    fake = FakeMoonraker()
    async with fake.serving() as port:
        async with aiohttp.ClientSession() as s:
            async with s.ws_connect(f"ws://127.0.0.1:{port}/websocket") as ws:
                await ws.send_json(
                    {"jsonrpc": "2.0", "id": 1, "method": "printer.objects.subscribe", "params": {}}
                )
                msg = await ws.receive_json()
                assert msg["id"] == 1
                assert "result" in msg
                assert "status" in msg["result"]
