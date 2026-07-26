"""Tests for BambuLanAdapter.start_job — MQTT project_file command (Task 7).

Bambu LAN write surface (v1 -> Task 7 upgrade):
  start_job -> publish device/{serial}/request
               {"print": {"command": "project_file", ...}}
  (previously an intentional ControlResult(ok=False, "...deferred...") stub —
   see tests/test_bambu_write.py for the pre-Task-7 behavior.)

Paho MQTT client is mocked — no real broker needed. Pattern reused from
tests/test_bambu_write.py.
"""
from __future__ import annotations

import asyncio
import json
from unittest.mock import MagicMock, patch

import pytest

from printerp_bridge.adapters.bambu_lan import BambuLanAdapter


# ---------------------------------------------------------------------------
# Helpers (same pattern as test_bambu_write.py)
# ---------------------------------------------------------------------------

def _patch_paho():
    patcher = patch("printerp_bridge.adapters.bambu_lan.mqtt.Client")
    MockClient = patcher.start()
    instance = MagicMock()
    MockClient.return_value = instance
    return patcher, MockClient, instance


async def _connected_adapter(inst) -> BambuLanAdapter:
    """Create and connect a BambuLanAdapter with paho mocked. Fires CONNACK rc=0."""
    adapter = BambuLanAdapter(
        printer_id="b-start",
        name="Bambu Start Job Test",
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
# start_job — with an AMS slot selected
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_start_job_publishes_project_file_with_ams_slot():
    patcher, _, inst = _patch_paho()
    try:
        adapter = await _connected_adapter(inst)
        result = await adapter.start_job("job7.gcode.3mf", 7, ams_slot=2)
        await adapter.disconnect()
    finally:
        patcher.stop()

    assert result.ok is True

    publish_calls = inst.publish.call_args_list
    assert len(publish_calls) >= 1
    topic, payload = publish_calls[-1][0][0], publish_calls[-1][0][1]
    assert topic == "device/ABCDEFG/request"

    msg = json.loads(payload)
    p = msg["print"]
    assert p["command"] == "project_file"
    assert p["param"] == "Metadata/plate_1.gcode"
    assert p["subtask_name"] == "job7.gcode.3mf"
    assert p["subtask_id"] == "7"
    # P-series prints from /sdcard/cache/ — where upload_gcode STORs the .3mf.
    # Verified against a real P1P (fw 01.09) on 2026-07-20; the SD root path
    # published rc=0 but left the printer IDLE.
    assert p["url"] == "file:///sdcard/cache/job7.gcode.3mf"
    assert p["use_ams"] is True
    assert p["ams_mapping"] == [2]
    assert p["bed_leveling"] is True
    assert p["flow_cali"] is False
    assert p["vibration_cali"] is False
    assert p["layer_inspect"] is False
    assert p["timelapse"] is False


# ---------------------------------------------------------------------------
# start_job — no AMS slot (external spool / single-material printer)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_start_job_without_ams_slot_disables_ams():
    patcher, _, inst = _patch_paho()
    try:
        adapter = await _connected_adapter(inst)
        result = await adapter.start_job("job8.gcode", 8, ams_slot=-1)
        await adapter.disconnect()
    finally:
        patcher.stop()

    assert result.ok is True
    msg = json.loads(inst.publish.call_args_list[-1][0][1])
    p = msg["print"]
    assert p["use_ams"] is False
    assert p["ams_mapping"] == []
    # Raw .gcode is normalised to <stem>.gcode.3mf — P-series firmware refuses
    # to print raw gcode, so upload_gcode wraps it and both sides must agree
    # on the same SD name.
    assert p["subtask_name"] == "job8.gcode.3mf"
    assert p["url"] == "file:///sdcard/cache/job8.gcode.3mf"
    assert p["subtask_id"] == "8"


@pytest.mark.asyncio
async def test_start_job_ams_slot_defaults_to_disabled_when_omitted():
    """ams_slot is an optional kwarg (LSP-compatible with the base signature) —
    callers that only pass remote_filename/job_id must still get use_ams=False."""
    patcher, _, inst = _patch_paho()
    try:
        adapter = await _connected_adapter(inst)
        result = await adapter.start_job("legacy.gcode", 9)
        await adapter.disconnect()
    finally:
        patcher.stop()

    assert result.ok is True
    msg = json.loads(inst.publish.call_args_list[-1][0][1])
    assert msg["print"]["use_ams"] is False
    assert msg["print"]["ams_mapping"] == []


# ---------------------------------------------------------------------------
# Failure paths — never raise, always ControlResult(ok=False)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_start_job_not_connected_returns_control_result_not_raise():
    """No connect()/CONNACK ever happened -> ControlResult(ok=False), no raise."""
    adapter = BambuLanAdapter(
        printer_id="b-noconn",
        name="Bambu No Conn",
        host="10.0.0.6",
        port=8883,
        api_key="12345678",
        serial_number="HIJKLMN",
    )
    result = await adapter.start_job("model.gcode", 1, ams_slot=0)
    assert result.ok is False
    assert result.detail != ""


@pytest.mark.asyncio
async def test_start_job_mqtt_publish_error_returns_control_result_not_raise():
    patcher, _, inst = _patch_paho()
    try:
        adapter = await _connected_adapter(inst)
        inst.publish.side_effect = RuntimeError("MQTT publish failed")
        result = await adapter.start_job("model.gcode", 1, ams_slot=0)
        await adapter.disconnect()
    finally:
        patcher.stop()

    assert result.ok is False
    assert result.detail != ""
