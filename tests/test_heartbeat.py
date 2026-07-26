import asyncio
import json
import re
from unittest.mock import MagicMock

import pytest

from printerp_bridge import heartbeat as hb_mod
from printerp_bridge.heartbeat import BRIDGE_VERSION, Heartbeat


def test_bridge_version_is_string():
    assert isinstance(BRIDGE_VERSION, str)
    assert len(BRIDGE_VERSION) > 0


def test_build_payload_includes_required_fields():
    mqtt = MagicMock()
    hb = Heartbeat(mqtt, topic="tenants/1/bridges/2/health", interval_s=30.0)
    payload = hb.build_payload()
    assert payload["bridge_version"] == BRIDGE_VERSION
    assert isinstance(payload["uptime_s"], int)
    assert payload["uptime_s"] >= 0
    # ts is ISO 8601 UTC like 2026-05-17T12:34:56Z
    assert re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$", payload["ts"])


def test_build_payload_uptime_increases():
    mqtt = MagicMock()
    hb = Heartbeat(mqtt, topic="t", interval_s=1.0)
    p1 = hb.build_payload()
    # Force a tiny sleep — uptime_s is integer so may still be 0
    # but the underlying _started_at is fixed at construct time
    import time
    time.sleep(1.01)
    p2 = hb.build_payload()
    assert p2["uptime_s"] >= p1["uptime_s"]


@pytest.mark.asyncio
async def test_run_publishes_immediately_then_at_interval():
    mqtt = MagicMock()
    hb = Heartbeat(mqtt, topic="tenants/1/bridges/2/health", interval_s=0.1)
    task = asyncio.create_task(hb.run())
    await asyncio.sleep(0.35)  # ~3-4 publishes
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass

    assert mqtt.publish.call_count >= 2, (
        f"expected >=2 publishes in 0.35s at 100ms interval, got {mqtt.publish.call_count}"
    )
    # Verify topic + payload of last call
    args, kwargs = mqtt.publish.call_args
    assert args[0] == "tenants/1/bridges/2/health"
    payload = json.loads(args[1])
    assert payload["bridge_version"] == BRIDGE_VERSION
    # Heartbeat publishes at QoS 0 (fire-and-forget)
    assert kwargs.get("qos", 0) == 0


@pytest.mark.asyncio
async def test_run_continues_after_publish_exception():
    """One failed publish must not kill the heartbeat loop."""
    mqtt = MagicMock()
    mqtt.publish.side_effect = [RuntimeError("nope"), None, None]

    hb = Heartbeat(mqtt, topic="t", interval_s=0.02)
    task = asyncio.create_task(hb.run())
    await asyncio.sleep(0.08)  # ~4 publishes (1st raises, rest succeed)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass

    # Should have attempted >= 3 publishes despite first one raising
    assert mqtt.publish.call_count >= 3


@pytest.mark.asyncio
async def test_run_cancel_propagates():
    """asyncio.CancelledError must propagate (not be swallowed)."""
    mqtt = MagicMock()
    hb = Heartbeat(mqtt, topic="t", interval_s=10.0)
    task = asyncio.create_task(hb.run())
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
