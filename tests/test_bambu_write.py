"""Tests for BambuLanAdapter write methods (Phase 3-C Task 5).

Paho MQTT client is mocked — no real broker needed.

Bambu LAN write surface (v1):
  upload_gcode  -> real FTPS upload (Task 6) — see tests/test_bambu_ftps.py
  start_job     -> MQTT project_file command (Task 7) — see tests/test_bambu_start_job.py
  pause         -> publish device/{serial}/request  {"print":{"sequence_id":"0","command":"pause"}}
  resume        -> publish device/{serial}/request  {"print":{"sequence_id":"0","command":"resume"}}
  cancel        -> publish device/{serial}/request  {"print":{"sequence_id":"0","command":"stop"}}
"""
from __future__ import annotations

import asyncio
import json
from unittest.mock import MagicMock, call, patch

import pytest

from printerp_bridge.adapters.bambu_lan import BambuLanAdapter


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _patch_paho():
    patcher = patch("printerp_bridge.adapters.bambu_lan.mqtt.Client")
    MockClient = patcher.start()
    instance = MagicMock()
    MockClient.return_value = instance
    return patcher, MockClient, instance


async def _connected_adapter(inst) -> BambuLanAdapter:
    """Create and connect a BambuLanAdapter with paho mocked.  Fires CONNACK rc=0."""
    adapter = BambuLanAdapter(
        printer_id="b-write",
        name="Bambu Write Test",
        host="10.0.0.5",
        port=8883,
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
    return adapter


# ---------------------------------------------------------------------------
# upload_gcode — real FTPS upload as of Task 6; see tests/test_bambu_ftps.py
# for the full mocked-ftplib coverage (success + failure paths).
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# start_job — MQTT project_file command (Task 7); full coverage lives in
# tests/test_bambu_start_job.py. No test here anymore — kept as a pointer.
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# pause
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_pause_publishes_correct_mqtt_payload():
    patcher, _, inst = _patch_paho()
    try:
        adapter = await _connected_adapter(inst)
        result = await adapter.pause()
        await adapter.disconnect()
    finally:
        patcher.stop()

    assert result.ok is True

    # Verify publish was called with the correct topic and payload
    publish_calls = inst.publish.call_args_list
    assert len(publish_calls) >= 1
    topic, payload = publish_calls[-1][0][0], publish_calls[-1][0][1]
    assert topic == "device/ABCDEFG/request"
    msg = json.loads(payload)
    assert msg["print"]["command"] == "pause"


# ---------------------------------------------------------------------------
# resume
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_resume_publishes_correct_mqtt_payload():
    patcher, _, inst = _patch_paho()
    try:
        adapter = await _connected_adapter(inst)
        result = await adapter.resume()
        await adapter.disconnect()
    finally:
        patcher.stop()

    assert result.ok is True

    publish_calls = inst.publish.call_args_list
    assert len(publish_calls) >= 1
    topic, payload = publish_calls[-1][0][0], publish_calls[-1][0][1]
    assert topic == "device/ABCDEFG/request"
    msg = json.loads(payload)
    assert msg["print"]["command"] == "resume"


# ---------------------------------------------------------------------------
# cancel
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_cancel_publishes_correct_mqtt_payload():
    patcher, _, inst = _patch_paho()
    try:
        adapter = await _connected_adapter(inst)
        result = await adapter.cancel()
        await adapter.disconnect()
    finally:
        patcher.stop()

    assert result.ok is True

    publish_calls = inst.publish.call_args_list
    assert len(publish_calls) >= 1
    topic, payload = publish_calls[-1][0][0], publish_calls[-1][0][1]
    assert topic == "device/ABCDEFG/request"
    msg = json.loads(payload)
    assert msg["print"]["command"] == "stop"


# ---------------------------------------------------------------------------
# Failure path — publish raises (e.g. client disconnected)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_pause_mqtt_publish_error_returns_control_result_not_raise():
    """If paho publish raises, adapter returns ControlResult(ok=False) — no exception."""
    patcher, _, inst = _patch_paho()
    try:
        adapter = await _connected_adapter(inst)
        inst.publish.side_effect = RuntimeError("MQTT publish failed")
        result = await adapter.pause()
        await adapter.disconnect()
    finally:
        patcher.stop()

    assert result.ok is False
    assert result.detail != ""


@pytest.mark.asyncio
async def test_resume_mqtt_publish_error_returns_control_result_not_raise():
    patcher, _, inst = _patch_paho()
    try:
        adapter = await _connected_adapter(inst)
        inst.publish.side_effect = RuntimeError("MQTT publish failed")
        result = await adapter.resume()
        await adapter.disconnect()
    finally:
        patcher.stop()

    assert result.ok is False
    assert result.detail != ""


@pytest.mark.asyncio
async def test_cancel_mqtt_publish_error_returns_control_result_not_raise():
    patcher, _, inst = _patch_paho()
    try:
        adapter = await _connected_adapter(inst)
        inst.publish.side_effect = RuntimeError("MQTT publish failed")
        result = await adapter.cancel()
        await adapter.disconnect()
    finally:
        patcher.stop()

    assert result.ok is False
    assert result.detail != ""
