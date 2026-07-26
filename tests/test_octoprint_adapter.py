"""Integration tests for OctoPrintAdapter against FakeOctoPrint fixture."""
from __future__ import annotations

import asyncio
import pytest

from printerp_bridge.adapters.octoprint import OctoPrintAdapter, _map_state
from tests.fixtures.fake_octoprint import FakeOctoPrint


@pytest.mark.asyncio
async def test_adapter_connects_to_running_octoprint():
    fake = FakeOctoPrint()
    async with fake.serving() as port:
        adapter = OctoPrintAdapter(
            printer_id="o-test", name="OctoPrint Test",
            host="127.0.0.1", port=port, api_key="test-api-key",
        )
        await adapter.connect()
        assert await adapter.health_check() is True
        await adapter.disconnect()


@pytest.mark.asyncio
async def test_adapter_polls_initial_idle_state():
    fake = FakeOctoPrint()
    fake.state["printer"]["temperature"]["tool0"]["actual"] = 30.5
    fake.state["printer"]["temperature"]["bed"]["actual"] = 25.0

    async with fake.serving() as port:
        adapter = OctoPrintAdapter(
            printer_id="o-002", name="N",
            host="127.0.0.1", port=port, api_key="test-api-key",
        )
        adapter.POLL_INTERVAL_IDLE_S = 0.1
        await adapter.connect()

        point = await asyncio.wait_for(adapter.stream_telemetry().__anext__(), timeout=2.0)
        assert point.printer_id == "o-002"
        assert point.state == "idle"
        assert point.extruder_temp_c == 30.5
        assert point.bed_temp_c == 25.0

        await adapter.disconnect()


@pytest.mark.asyncio
async def test_adapter_picks_up_state_change_to_printing():
    fake = FakeOctoPrint()

    async with fake.serving() as port:
        adapter = OctoPrintAdapter(
            printer_id="o-003", name="N",
            host="127.0.0.1", port=port, api_key="test-api-key",
        )
        adapter.POLL_INTERVAL_IDLE_S = 0.1
        adapter.POLL_INTERVAL_PRINTING_S = 0.1
        await adapter.connect()

        stream = adapter.stream_telemetry()
        first = await asyncio.wait_for(stream.__anext__(), timeout=2.0)
        assert first.state == "idle"

        # Mutate fake to simulate print start
        fake.state["printer"]["state"]["text"] = "Printing"
        fake.state["printer"]["state"]["flags"] = {
            "operational": True, "printing": True, "paused": False,
            "error": False, "ready": False, "closedOrError": False,
        }
        fake.state["printer"]["temperature"]["tool0"]["actual"] = 215.0
        fake.state["printer"]["temperature"]["tool0"]["target"] = 215.0
        fake.state["job"]["state"] = "Printing"
        fake.state["job"]["progress"]["completion"] = 25.0
        fake.state["job"]["progress"]["printTimeLeft"] = 1800

        for _ in range(30):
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
async def test_adapter_picks_up_chamber_temperature_when_present():
    fake = FakeOctoPrint()
    fake.state["printer"]["temperature"]["chamber"] = {"actual": 32.0, "target": 30.0, "offset": 0}

    async with fake.serving() as port:
        adapter = OctoPrintAdapter(
            printer_id="o-cham", name="N",
            host="127.0.0.1", port=port, api_key="test-api-key",
        )
        adapter.POLL_INTERVAL_IDLE_S = 0.1
        await adapter.connect()

        point = await asyncio.wait_for(adapter.stream_telemetry().__anext__(), timeout=2.0)
        assert point.chamber_temp_c == 32.0

        await adapter.disconnect()


@pytest.mark.asyncio
async def test_adapter_auth_failure_does_not_crash_poll_loop():
    fake = FakeOctoPrint()
    fake.api_key_required = "correct-key"

    async with fake.serving() as port:
        adapter = OctoPrintAdapter(
            printer_id="o-004", name="N",
            host="127.0.0.1", port=port, api_key="wrong-key",
        )
        adapter.POLL_INTERVAL_IDLE_S = 0.1
        await adapter.connect()  # /api/version no auth → succeeds

        await asyncio.sleep(0.3)
        assert await adapter.health_check() is True
        assert len(fake.auth_failures) >= 1

        await adapter.disconnect()


@pytest.mark.asyncio
async def test_adapter_connect_to_unreachable_host_raises():
    adapter = OctoPrintAdapter(
        printer_id="o-005", name="N",
        host="127.0.0.1", port=1, api_key="x",
    )
    with pytest.raises(Exception):
        await adapter.connect()


@pytest.mark.asyncio
async def test_stream_raises_connection_error_when_poll_loop_stops():
    fake = FakeOctoPrint()
    async with fake.serving() as port:
        adapter = OctoPrintAdapter(
            printer_id="o-006", name="N",
            host="127.0.0.1", port=port, api_key="test-api-key",
        )
        adapter.POLL_INTERVAL_IDLE_S = 5.0
        await adapter.connect()

        # Let poll task start running, then cancel
        await asyncio.sleep(0.05)
        adapter._poll_task.cancel()  # type: ignore[union-attr]

        stream = adapter.stream_telemetry()
        with pytest.raises(ConnectionError):
            for _ in range(5):
                await asyncio.wait_for(stream.__anext__(), timeout=2.0)

        await adapter.disconnect()


def test_state_mapping_covers_known_octoprint_states():
    assert _map_state("Operational") == "idle"
    assert _map_state("Ready") == "idle"
    assert _map_state("Cancelled") == "idle"
    assert _map_state("Printing") == "printing"
    assert _map_state("Paused") == "paused"
    assert _map_state("Pausing") == "paused"
    assert _map_state("Error") == "error"
    assert _map_state("Offline") == "error"
    assert _map_state("Closed") == "error"
    assert _map_state("Closed or Error") == "error"  # spaces stripped
    assert _map_state("operational") == "idle"  # case-insensitive
    assert _map_state("weird-thing") == "unknown"

    # Fallback to flags
    assert _map_state("", {"error": True}) == "error"
    assert _map_state("", {"printing": True}) == "printing"
    assert _map_state("", {"paused": True}) == "paused"
    assert _map_state("", {"operational": True}) == "idle"
    assert _map_state("", {}) == "unknown"
    assert _map_state("", None) == "unknown"
