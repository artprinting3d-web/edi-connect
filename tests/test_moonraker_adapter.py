"""Integration tests for MoonrakerAdapter against FakeMoonraker fixture."""
from __future__ import annotations

import asyncio
import pytest

from printerp_bridge.adapters.moonraker import MoonrakerAdapter
from tests.fixtures.fake_moonraker import FakeMoonraker


@pytest.mark.asyncio
async def test_adapter_connects_to_running_moonraker():
    fake = FakeMoonraker()
    async with fake.serving() as port:
        adapter = MoonrakerAdapter(
            printer_id="p-test-001",
            name="Test Printer",
            host="127.0.0.1",
            port=port,
        )
        await adapter.connect()
        assert await adapter.health_check() is True
        await adapter.disconnect()


@pytest.mark.asyncio
async def test_adapter_stream_emits_initial_snapshot():
    fake = FakeMoonraker()
    fake.state["extruder"]["temperature"] = 30.5
    fake.state["extruder"]["target"] = 0.0
    fake.state["heater_bed"]["temperature"] = 25.0
    fake.state["print_stats"]["state"] = "standby"

    async with fake.serving() as port:
        adapter = MoonrakerAdapter(
            printer_id="p-002",
            name="N",
            host="127.0.0.1",
            port=port,
        )
        await adapter.connect()

        async for point in adapter.stream_telemetry():
            assert point.printer_id == "p-002"
            assert point.state == "idle"  # standby -> idle in our mapping
            assert point.extruder_temp_c == 30.5
            assert point.extruder_target_c == 0.0
            assert point.bed_temp_c == 25.0
            break

        await adapter.disconnect()


@pytest.mark.asyncio
async def test_adapter_stream_picks_up_pushed_update():
    fake = FakeMoonraker()
    fake.state["print_stats"]["state"] = "standby"

    async with fake.serving() as port:
        adapter = MoonrakerAdapter(
            printer_id="p-003",
            name="N",
            host="127.0.0.1",
            port=port,
        )
        await adapter.connect()

        # Start consuming stream
        stream = adapter.stream_telemetry()
        # First point — initial snapshot (state=idle)
        first = await stream.__anext__()
        assert first.state == "idle"

        # Push an update from the fake
        await fake.push_status(
            {
                "print_stats": {"state": "printing", "filename": "test.gcode", "print_duration": 60.0},
                "display_status": {"progress": 0.25},
                "extruder": {"temperature": 215.0, "target": 215.0},
            }
        )
        await asyncio.sleep(0)  # let the WS writer flush

        # Next stream point should reflect the update
        second = await asyncio.wait_for(stream.__anext__(), timeout=2.0)
        assert second.state == "printing"
        assert second.progress_pct == 25.0
        assert second.extruder_temp_c == 215.0

        await adapter.disconnect()


@pytest.mark.asyncio
async def test_adapter_connect_to_unreachable_host_raises():
    """Adapter raises on connect failure (caller decides retry policy)."""
    adapter = MoonrakerAdapter(
        printer_id="p-004",
        name="N",
        host="127.0.0.1",
        port=1,  # unreachable
    )
    with pytest.raises(Exception):  # aiohttp/websockets connection error
        await adapter.connect()


@pytest.mark.asyncio
async def test_stream_raises_connection_error_when_ws_closes():
    fake = FakeMoonraker()
    async with fake.serving() as port:
        adapter = MoonrakerAdapter(
            printer_id="p-test", name="N",
            host="127.0.0.1", port=port,
        )
        await adapter.connect()
        # Force-close the WS
        await adapter._ws.close()
        # Stream should raise after the reader's finally injects None
        stream = adapter.stream_telemetry()
        with pytest.raises(ConnectionError):
            # Consume initial snapshot + any pending then hit the None sentinel
            for _ in range(10):
                await asyncio.wait_for(stream.__anext__(), timeout=2.0)
        await adapter.disconnect()


@pytest.mark.asyncio
async def test_adapter_state_mapping_covers_known_moonraker_states():
    """Moonraker print_stats.state values map to our unified state vocabulary."""
    from printerp_bridge.adapters.moonraker import _map_state
    assert _map_state("standby") == "idle"
    assert _map_state("printing") == "printing"
    assert _map_state("paused") == "paused"
    assert _map_state("error") == "error"
    assert _map_state("complete") == "idle"  # post-print, back to idle
    assert _map_state("cancelled") == "idle"
    assert _map_state("unknown-thing") == "unknown"
