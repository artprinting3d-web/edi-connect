"""Tests for OctoPrintAdapter write methods (Phase 3-C Task 5).

All assertions run against the in-process FakeOctoPrint aiohttp server.
No real printer is involved.

OctoPrint write surface:
  upload_gcode  -> POST /api/files/local  (multipart: file + select=false + print=false)
  start_job     -> POST /api/job  {"command": "start"}
  pause         -> POST /api/job  {"command": "pause", "action": "pause"}
  resume        -> POST /api/job  {"command": "pause", "action": "resume"}
  cancel        -> POST /api/job  {"command": "cancel"}
"""
from __future__ import annotations

import os
import tempfile

import pytest

from printerp_bridge.adapters.octoprint import OctoPrintAdapter
from tests.fixtures.fake_octoprint import FakeOctoPrint


def _make_adapter(port: int) -> OctoPrintAdapter:
    return OctoPrintAdapter(
        printer_id="op-write-test",
        name="OctoPrint Write Test",
        host="127.0.0.1",
        port=port,
        api_key="test-api-key",
    )


# ---------------------------------------------------------------------------
# upload_gcode
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_upload_gcode_returns_ok_and_fake_records_filename():
    fake = FakeOctoPrint()
    async with fake.serving() as port:
        adapter = _make_adapter(port)
        await adapter.connect()

        with tempfile.NamedTemporaryFile(suffix=".gcode", delete=False) as fh:
            fh.write(b"; test gcode\nG28\n")
            tmp_path = fh.name

        try:
            result = await adapter.upload_gcode(tmp_path, "my_model.gcode")
        finally:
            os.unlink(tmp_path)
            await adapter.disconnect()

    assert result.ok is True
    assert any(
        a["action"] == "upload" and a["filename"] == "my_model.gcode"
        for a in fake.actions
    )


# ---------------------------------------------------------------------------
# start_job
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_start_job_returns_ok_and_fake_records_action():
    fake = FakeOctoPrint()
    async with fake.serving() as port:
        adapter = _make_adapter(port)
        await adapter.connect()
        result = await adapter.start_job("my_model.gcode", job_id=1)
        await adapter.disconnect()

    assert result.ok is True
    assert any(a["action"] == "start" for a in fake.actions)


# ---------------------------------------------------------------------------
# pause
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_pause_returns_ok_and_fake_records_action():
    fake = FakeOctoPrint()
    async with fake.serving() as port:
        adapter = _make_adapter(port)
        await adapter.connect()
        result = await adapter.pause()
        await adapter.disconnect()

    assert result.ok is True
    assert any(a["action"] == "pause" for a in fake.actions)


# ---------------------------------------------------------------------------
# resume
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_resume_returns_ok_and_fake_records_action():
    fake = FakeOctoPrint()
    async with fake.serving() as port:
        adapter = _make_adapter(port)
        await adapter.connect()
        result = await adapter.resume()
        await adapter.disconnect()

    assert result.ok is True
    assert any(a["action"] == "resume" for a in fake.actions)


# ---------------------------------------------------------------------------
# cancel
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_cancel_returns_ok_and_fake_records_action():
    fake = FakeOctoPrint()
    async with fake.serving() as port:
        adapter = _make_adapter(port)
        await adapter.connect()
        result = await adapter.cancel()
        await adapter.disconnect()

    assert result.ok is True
    assert any(a["action"] == "cancel" for a in fake.actions)


# ---------------------------------------------------------------------------
# Failure paths — adapter must NEVER raise; returns ControlResult(ok=False)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_upload_gcode_failure_returns_control_result_not_raise():
    fake = FakeOctoPrint()
    async with fake.serving() as port:
        adapter = _make_adapter(port)
        await adapter.connect()
        fake.force_failure = True

        with tempfile.NamedTemporaryFile(suffix=".gcode", delete=False) as fh:
            fh.write(b"; test\n")
            tmp_path = fh.name

        try:
            result = await adapter.upload_gcode(tmp_path, "fail.gcode")
        finally:
            os.unlink(tmp_path)
            await adapter.disconnect()

    assert result.ok is False
    assert result.detail != ""


@pytest.mark.asyncio
async def test_start_job_failure_returns_control_result_not_raise():
    fake = FakeOctoPrint()
    async with fake.serving() as port:
        adapter = _make_adapter(port)
        await adapter.connect()
        fake.force_failure = True
        result = await adapter.start_job("fail.gcode", job_id=1)
        await adapter.disconnect()

    assert result.ok is False
    assert result.detail != ""


@pytest.mark.asyncio
async def test_pause_failure_returns_control_result_not_raise():
    fake = FakeOctoPrint()
    async with fake.serving() as port:
        adapter = _make_adapter(port)
        await adapter.connect()
        fake.force_failure = True
        result = await adapter.pause()
        await adapter.disconnect()

    assert result.ok is False
    assert result.detail != ""


@pytest.mark.asyncio
async def test_resume_failure_returns_control_result_not_raise():
    fake = FakeOctoPrint()
    async with fake.serving() as port:
        adapter = _make_adapter(port)
        await adapter.connect()
        fake.force_failure = True
        result = await adapter.resume()
        await adapter.disconnect()

    assert result.ok is False
    assert result.detail != ""


@pytest.mark.asyncio
async def test_cancel_failure_returns_control_result_not_raise():
    fake = FakeOctoPrint()
    async with fake.serving() as port:
        adapter = _make_adapter(port)
        await adapter.connect()
        fake.force_failure = True
        result = await adapter.cancel()
        await adapter.disconnect()

    assert result.ok is False
    assert result.detail != ""
