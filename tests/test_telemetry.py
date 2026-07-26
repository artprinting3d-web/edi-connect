"""Tests for TelemetryBatcher — aggregates per-printer telemetry points
into a single MQTT publish every N seconds.
"""
from __future__ import annotations

import asyncio
import json
from unittest.mock import MagicMock

import pytest

from printerp_bridge.adapters.base import TelemetryPoint
from printerp_bridge.telemetry import TelemetryBatcher


def _make_point(ts: str, state: str = "printing", temp: float = 215.0) -> TelemetryPoint:
    return TelemetryPoint(
        ts=ts,
        printer_id="p-001",
        state=state,
        extruder_temp_c=temp,
        progress_pct=10.0,
    )


@pytest.mark.asyncio
async def test_batcher_publishes_latest_point_after_interval():
    mqtt = MagicMock()
    batcher = TelemetryBatcher(
        mqtt=mqtt,
        topic="tenants/1/bridges/2/telemetry/p-001",
        window_s=0.1,
    )
    task = asyncio.create_task(batcher.run())

    batcher.enqueue(_make_point("2026-05-17T13:00:00Z", temp=210.0))
    batcher.enqueue(_make_point("2026-05-17T13:00:01Z", temp=212.0))
    batcher.enqueue(_make_point("2026-05-17T13:00:02Z", temp=215.0))

    await asyncio.sleep(0.15)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass

    assert mqtt.publish.call_count >= 1
    args, kwargs = mqtt.publish.call_args
    assert args[0] == "tenants/1/bridges/2/telemetry/p-001"
    payload = json.loads(args[1])
    # Latest point wins (the batcher publishes the most recent state, not an average)
    assert payload["extruder"]["temp_c"] == 215.0
    assert kwargs.get("qos", 0) == 0


@pytest.mark.asyncio
async def test_batcher_silent_when_no_points_enqueued():
    mqtt = MagicMock()
    batcher = TelemetryBatcher(
        mqtt=mqtt,
        topic="tenants/1/bridges/2/telemetry/p-001",
        window_s=0.05,
    )
    task = asyncio.create_task(batcher.run())
    await asyncio.sleep(0.15)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    # No publishes when no enqueue calls
    assert mqtt.publish.call_count == 0


@pytest.mark.asyncio
async def test_batcher_continues_after_publish_exception():
    mqtt = MagicMock()
    mqtt.publish.side_effect = [RuntimeError("boom"), None, None]
    batcher = TelemetryBatcher(
        mqtt=mqtt,
        topic="t",
        window_s=0.05,
    )
    task = asyncio.create_task(batcher.run())

    for i in range(6):
        batcher.enqueue(_make_point(f"2026-05-17T13:00:0{i}Z"))
        await asyncio.sleep(0.06)

    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass

    # Should have attempted multiple publishes despite first one raising
    assert mqtt.publish.call_count >= 3


@pytest.mark.asyncio
async def test_batcher_cancel_propagates():
    mqtt = MagicMock()
    batcher = TelemetryBatcher(mqtt=mqtt, topic="t", window_s=1.0)
    task = asyncio.create_task(batcher.run())
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.asyncio
async def test_batcher_publishes_immediately_on_error_state_transition():
    mqtt = MagicMock()
    batcher = TelemetryBatcher(mqtt=mqtt, topic="t", window_s=10.0)
    task = asyncio.create_task(batcher.run())

    batcher.enqueue(_make_point("t1", state="printing"))
    await asyncio.sleep(0.05)
    # Simulate the windowed publish having set _last_published_state
    batcher._last_published_state = "printing"
    # Now an error transition should publish immediately
    err = TelemetryPoint(ts="t2", printer_id="p-001", state="error")
    batcher.enqueue(err)

    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass

    # 1 immediate publish for error state transition
    assert mqtt.publish.call_count >= 1
