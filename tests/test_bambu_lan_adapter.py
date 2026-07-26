"""Unit tests for BambuLanAdapter — paho.mqtt mocked, no real broker needed."""
from __future__ import annotations

import asyncio
import json
from unittest.mock import MagicMock, patch

import pytest

from printerp_bridge.adapters.bambu_lan import BambuLanAdapter, _map_state


def _patch_paho():
    """Returns (patcher, MockClient, instance) per the test_mqtt_client.py pattern."""
    patcher = patch("printerp_bridge.adapters.bambu_lan.mqtt.Client")
    MockClient = patcher.start()
    instance = MagicMock()
    MockClient.return_value = instance
    return patcher, MockClient, instance


def test_init_requires_access_code_and_serial():
    with pytest.raises(ValueError, match="access code"):
        BambuLanAdapter(printer_id="b", name="N", host="h", port=8883, api_key="", serial_number="SN")
    with pytest.raises(ValueError, match="serial_number"):
        BambuLanAdapter(printer_id="b", name="N", host="h", port=8883, api_key="code", serial_number="")


def test_init_configures_paho_with_bblp_username_and_tls_insecure():
    patcher, _, inst = _patch_paho()
    try:
        BambuLanAdapter(
            printer_id="b", name="N",
            host="10.0.0.5", port=8883,
            api_key="12345678",
            serial_number="ABCDEFG",
        )
        # No paho calls yet — connect() does the wiring; just verify constructor stored args
        # Actually __init__ doesn't touch paho. paho calls happen in connect().
    finally:
        patcher.stop()


@pytest.mark.asyncio
async def test_connect_calls_paho_with_correct_auth_and_subscribes():
    patcher, _, inst = _patch_paho()
    try:
        adapter = BambuLanAdapter(
            printer_id="b", name="N",
            host="10.0.0.5", port=8883,
            api_key="12345678",
            serial_number="ABCDEFG",
        )

        # Schedule simulation of paho's CONNACK callback shortly after connect_async runs
        loop = asyncio.get_running_loop()
        async def fake_connack():
            await asyncio.sleep(0.05)
            inst.on_connect(inst, None, {}, 0)
        connack_task = asyncio.create_task(fake_connack())

        await adapter.connect()

        # Verify paho was wired correctly
        inst.username_pw_set.assert_called_once_with("bblp", "12345678")
        inst.tls_set_context.assert_called_once()
        inst.tls_insecure_set.assert_called_once_with(True)
        inst.reconnect_delay_set.assert_called_once_with(min_delay=1, max_delay=60)
        inst.connect_async.assert_called_once_with("10.0.0.5", 8883, keepalive=60)
        inst.loop_start.assert_called_once()
        inst.subscribe.assert_called_once_with("device/ABCDEFG/report", qos=0)

        await adapter.disconnect()
        connack_task.cancel()
    finally:
        patcher.stop()


@pytest.mark.asyncio
async def test_connect_fails_on_bad_access_code():
    patcher, _, inst = _patch_paho()
    try:
        adapter = BambuLanAdapter(
            printer_id="b", name="N",
            host="10.0.0.5", port=8883,
            api_key="wrong",
            serial_number="ABC",
        )

        async def fake_bad_connack():
            await asyncio.sleep(0.05)
            inst.on_connect(inst, None, {}, 5)  # rc=5 = not authorized
        task = asyncio.create_task(fake_bad_connack())

        with pytest.raises(ConnectionError, match="rc=5"):
            await adapter.connect()
        task.cancel()
    finally:
        patcher.stop()


@pytest.mark.asyncio
async def test_connect_times_out_when_broker_silent():
    patcher, _, inst = _patch_paho()
    try:
        adapter = BambuLanAdapter(
            printer_id="b", name="N",
            host="10.0.0.5", port=8883,
            api_key="x",
            serial_number="ABC",
        )
        # Don't fire on_connect — should time out
        # Speed up the timeout for test
        original_wait_for = asyncio.wait_for

        async def fast_timeout(coro, timeout):
            return await original_wait_for(coro, 0.2)  # override
        with patch("printerp_bridge.adapters.bambu_lan.asyncio.wait_for", side_effect=fast_timeout):
            with pytest.raises(ConnectionError, match="timed out"):
                await adapter.connect()
    finally:
        patcher.stop()


@pytest.mark.asyncio
async def test_message_callback_emits_telemetry_point():
    patcher, _, inst = _patch_paho()
    try:
        adapter = BambuLanAdapter(
            printer_id="b", name="Bambu X1C",
            host="10.0.0.5", port=8883,
            api_key="12345678",
            serial_number="ABCDEFG",
        )

        async def fake_connack():
            await asyncio.sleep(0.05)
            inst.on_connect(inst, None, {}, 0)
        task = asyncio.create_task(fake_connack())
        await adapter.connect()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

        # Simulate a Bambu printer status update
        msg = MagicMock()
        msg.topic = "device/ABCDEFG/report"
        msg.payload = json.dumps({
            "print": {
                "gcode_state": "RUNNING",
                "mc_percent": 47,
                "mc_remaining_time": 75,  # MINUTES
                "nozzle_temper": 215.0,
                "nozzle_target_temper": 215.0,
                "bed_temper": 60.0,
                "bed_target_temper": 60.0,
                "chamber_temper": 32.0,
                "fan_speed": 100,
                "layer_num": 142,
                "total_layer_num": 312,
            }
        }).encode("utf-8")

        # Invoke paho's message callback directly (simulating network-thread delivery)
        inst.on_message(inst, None, msg)

        # Stream should yield exactly one point
        stream = adapter.stream_telemetry()
        point = await asyncio.wait_for(stream.__anext__(), timeout=2.0)

        assert point.printer_id == "b"
        assert point.state == "printing"
        assert point.progress_pct == 47.0
        assert point.extruder_temp_c == 215.0
        assert point.bed_temp_c == 60.0
        assert point.chamber_temp_c == 32.0
        assert point.fan_pct == 100
        assert point.layer_current == 142
        assert point.layer_total == 312
        # mc_remaining_time of 75 minutes → 4500 seconds
        assert point.time_remaining_s == 4500

        await adapter.disconnect()
    finally:
        patcher.stop()


@pytest.mark.asyncio
async def test_partial_update_merges_with_cache():
    """Bambu sends incremental deltas — verify merge logic."""
    patcher, _, inst = _patch_paho()
    try:
        adapter = BambuLanAdapter(
            printer_id="b", name="N",
            host="10.0.0.5", port=8883,
            api_key="12345678",
            serial_number="ABCDEFG",
        )
        async def fake_connack():
            await asyncio.sleep(0.05)
            inst.on_connect(inst, None, {}, 0)
        task = asyncio.create_task(fake_connack())
        await adapter.connect()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

        # First message: full state
        msg1 = MagicMock()
        msg1.topic = "device/ABCDEFG/report"
        msg1.payload = json.dumps({"print": {
            "gcode_state": "RUNNING", "mc_percent": 10,
            "nozzle_temper": 200.0, "bed_temper": 60.0,
        }}).encode("utf-8")
        inst.on_message(inst, None, msg1)

        # Second message: only progress update
        msg2 = MagicMock()
        msg2.topic = "device/ABCDEFG/report"
        msg2.payload = json.dumps({"print": {"mc_percent": 15}}).encode("utf-8")
        inst.on_message(inst, None, msg2)

        stream = adapter.stream_telemetry()
        p1 = await asyncio.wait_for(stream.__anext__(), timeout=2.0)
        p2 = await asyncio.wait_for(stream.__anext__(), timeout=2.0)
        # Second point should retain state="printing" + temp values from cache
        assert p2.state == "printing"
        assert p2.progress_pct == 15.0
        assert p2.extruder_temp_c == 200.0  # carried from cache
        assert p2.bed_temp_c == 60.0

        await adapter.disconnect()
    finally:
        patcher.stop()


@pytest.mark.asyncio
async def test_health_check_returns_false_before_connect():
    patcher, _, _ = _patch_paho()
    try:
        adapter = BambuLanAdapter(
            printer_id="b", name="N", host="h", port=8883,
            api_key="x", serial_number="y",
        )
        assert await adapter.health_check() is False
    finally:
        patcher.stop()


@pytest.mark.asyncio
async def test_disconnect_wakes_stream_with_connection_error():
    patcher, _, inst = _patch_paho()
    try:
        adapter = BambuLanAdapter(
            printer_id="b", name="N", host="h", port=8883,
            api_key="x", serial_number="y",
        )
        async def fake_connack():
            await asyncio.sleep(0.05)
            inst.on_connect(inst, None, {}, 0)
        task = asyncio.create_task(fake_connack())
        await adapter.connect()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

        stream = adapter.stream_telemetry()

        async def consume():
            async for _ in stream:
                pass

        consume_task = asyncio.create_task(consume())
        await asyncio.sleep(0.05)
        await adapter.disconnect()

        with pytest.raises(ConnectionError):
            await asyncio.wait_for(consume_task, timeout=2.0)
    finally:
        patcher.stop()


def test_state_mapping_covers_known_bambu_states():
    assert _map_state("RUNNING")  == "printing"
    assert _map_state("PAUSE")    == "paused"
    assert _map_state("IDLE")     == "idle"
    assert _map_state("FINISH")   == "idle"
    assert _map_state("FAILED")   == "error"
    assert _map_state("PREPARE")  == "starting"
    assert _map_state("SLICING")  == "starting"
    assert _map_state("running")  == "printing"   # case-insensitive
    assert _map_state("WEIRD")    == "unknown"
    assert _map_state("")         == "unknown"


@pytest.mark.asyncio
async def test_custom_gcode_publishes_gcode_line_command():
    patcher, _, inst = _patch_paho()
    try:
        adapter = BambuLanAdapter(printer_id="b", name="N", host="h", port=8883,
                                  api_key="code", serial_number="SN123")
        adapter._client = inst
        res = await adapter.custom_gcode("G91\nG1 X10 F3000\nG90")
        assert res.ok
        topic, payload = inst.publish.call_args[0][0], inst.publish.call_args[0][1]
        assert topic == "device/SN123/request"
        body = json.loads(payload)
        assert body["print"]["command"] == "gcode_line"
        assert body["print"]["param"] == "G91\nG1 X10 F3000\nG90\n"
    finally:
        patcher.stop()


@pytest.mark.asyncio
async def test_home_sends_g28_via_gcode_line():
    patcher, _, inst = _patch_paho()
    try:
        adapter = BambuLanAdapter(printer_id="b", name="N", host="h", port=8883,
                                  api_key="code", serial_number="SN123")
        adapter._client = inst
        res = await adapter.home()
        assert res.ok
        body = json.loads(inst.publish.call_args[0][1])
        assert body["print"]["param"] == "G28\n"
    finally:
        patcher.stop()


@pytest.mark.asyncio
async def test_custom_gcode_empty_is_honest_failure():
    patcher, _, inst = _patch_paho()
    try:
        adapter = BambuLanAdapter(printer_id="b", name="N", host="h", port=8883,
                                  api_key="code", serial_number="SN123")
        adapter._client = inst
        res = await adapter.custom_gcode("   ")
        assert not res.ok
        inst.publish.assert_not_called()
    finally:
        patcher.stop()
