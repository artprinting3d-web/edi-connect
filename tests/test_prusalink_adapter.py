"""Integration tests for PrusaLinkAdapter against FakePrusalink fixture."""
from __future__ import annotations

import asyncio
import pytest

from printerp_bridge.adapters.prusalink import PrusaLinkAdapter, _map_state
from tests.fixtures.fake_prusalink import FakePrusalink


@pytest.mark.asyncio
async def test_adapter_connects_to_running_prusalink():
    fake = FakePrusalink()
    async with fake.serving() as port:
        adapter = PrusaLinkAdapter(
            printer_id="p-test", name="Prusa Test",
            host="127.0.0.1", port=port, api_key="test-api-key",
        )
        await adapter.connect()
        assert await adapter.health_check() is True
        await adapter.disconnect()


@pytest.mark.asyncio
async def test_adapter_polls_initial_idle_state():
    fake = FakePrusalink()
    fake.state["printer"]["temp_nozzle"] = 28.5
    fake.state["printer"]["temp_bed"] = 25.0

    async with fake.serving() as port:
        adapter = PrusaLinkAdapter(
            printer_id="p-002", name="N",
            host="127.0.0.1", port=port, api_key="test-api-key",
        )
        # Speed up the first poll
        adapter.POLL_INTERVAL_IDLE_S = 0.1
        await adapter.connect()

        # Wait for first poll cycle (~0.1s + a bit)
        point = await asyncio.wait_for(adapter.stream_telemetry().__anext__(), timeout=2.0)
        assert point.printer_id == "p-002"
        assert point.state == "idle"
        assert point.extruder_temp_c == 28.5
        assert point.bed_temp_c == 25.0

        await adapter.disconnect()


@pytest.mark.asyncio
async def test_adapter_picks_up_state_change():
    fake = FakePrusalink()
    fake.state["printer"]["state"] = "IDLE"

    async with fake.serving() as port:
        adapter = PrusaLinkAdapter(
            printer_id="p-003", name="N",
            host="127.0.0.1", port=port, api_key="test-api-key",
        )
        adapter.POLL_INTERVAL_IDLE_S = 0.1
        adapter.POLL_INTERVAL_PRINTING_S = 0.1
        await adapter.connect()

        stream = adapter.stream_telemetry()
        first = await asyncio.wait_for(stream.__anext__(), timeout=2.0)
        assert first.state == "idle"

        # Mutate the fake to simulate a print starting
        fake.state["printer"]["state"] = "PRINTING"
        fake.state["printer"]["temp_nozzle"] = 215.0
        fake.state["printer"]["target_nozzle"] = 215.0
        fake.state["job"] = {
            "id": 7,
            "progress": 25.0,
            "time_remaining": 1800,
            "time_printing": 600,
        }

        # Drain until we see PRINTING (poll picks it up next iteration)
        for _ in range(20):
            point = await asyncio.wait_for(stream.__anext__(), timeout=2.0)
            if point.state == "printing":
                assert point.progress_pct == 25.0
                assert point.extruder_temp_c == 215.0
                assert point.time_remaining_s == 1800
                break
        else:
            pytest.fail("never saw printing state")

        await adapter.disconnect()


@pytest.mark.asyncio
async def test_adapter_auth_failure_logs_but_does_not_crash():
    fake = FakePrusalink()
    fake.api_key_required = "correct-key"

    async with fake.serving() as port:
        adapter = PrusaLinkAdapter(
            printer_id="p-004", name="N",
            host="127.0.0.1", port=port, api_key="wrong-key",
        )
        adapter.POLL_INTERVAL_IDLE_S = 0.1
        await adapter.connect()  # /api/version doesn't require auth → succeeds

        # Wait a bit — poll loop hits 401 repeatedly but does NOT crash
        await asyncio.sleep(0.3)
        # No telemetry yields because 401 returns None from _fetch_status
        # But adapter is still alive
        assert await adapter.health_check() is True
        assert len(fake.auth_failures) >= 1

        await adapter.disconnect()


@pytest.mark.asyncio
async def test_adapter_connect_to_unreachable_host_raises():
    adapter = PrusaLinkAdapter(
        printer_id="p-005", name="N",
        host="127.0.0.1", port=1, api_key="x",
    )
    with pytest.raises(Exception):
        await adapter.connect()


@pytest.mark.asyncio
async def test_stream_raises_connection_error_when_poll_loop_stops():
    """Verify that poll loop cancellation puts a sentinel into the queue and
    that stream_telemetry raises ConnectionError when it reads that sentinel."""
    fake = FakePrusalink()
    async with fake.serving() as port:
        adapter = PrusaLinkAdapter(
            printer_id="p-006", name="N",
            host="127.0.0.1", port=port, api_key="test-api-key",
        )
        adapter.POLL_INTERVAL_IDLE_S = 5.0
        await adapter.connect()

        # Yield to event loop so poll task actually starts and reaches sleep().
        await asyncio.sleep(0)

        # Cancel poll task; its finally block places None sentinel in queue.
        poll_task = adapter._poll_task  # type: ignore[union-attr]
        poll_task.cancel()
        try:
            await poll_task
        except asyncio.CancelledError:
            pass

        # Drain the sentinel from the queue directly.
        sentinel = adapter._update_queue.get_nowait()
        assert sentinel is None, "poll_loop finally must enqueue None sentinel"

        # Verify stream_telemetry raises ConnectionError when queue yields None.
        # Re-inject the sentinel and consume via stream_telemetry.
        adapter._update_queue.put_nowait(None)
        with pytest.raises(ConnectionError):
            # stream_telemetry is an async generator; __anext__ raises ConnectionError.
            await adapter.stream_telemetry().__anext__()

        await adapter.disconnect()


def test_state_mapping_covers_known_prusa_states():
    assert _map_state("IDLE") == "idle"
    assert _map_state("PRINTING") == "printing"
    assert _map_state("PAUSED") == "paused"
    assert _map_state("ERROR") == "error"
    assert _map_state("ATTENTION") == "error"
    assert _map_state("FINISHED") == "idle"
    assert _map_state("STOPPED") == "idle"
    assert _map_state("idle") == "idle"  # case-insensitive
    assert _map_state("unknown_thing") == "unknown"
    assert _map_state("") == "unknown"
