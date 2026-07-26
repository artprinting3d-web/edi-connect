"""Tests for PrusaLinkAdapter write methods (Phase 3-C Task 5).

All assertions run against the in-process FakePrusalink aiohttp server.
No real printer is involved.

PrusaLink write surface:
  upload_gcode  -> PUT  /api/v1/files/{storage}/{path}  (raw body)
  start_job     -> POST /api/v1/job  {"command":"start","path":"...","storage":"usb"}
  pause         -> GET /api/v1/job  (discover id) -> PUT /api/v1/job/{id} {"action":"pause"}
  resume        -> GET /api/v1/job  (discover id) -> PUT /api/v1/job/{id} {"action":"resume"}
  cancel        -> GET /api/v1/job  (discover id) -> DELETE /api/v1/job/{id}
"""
from __future__ import annotations

import os
import tempfile

import pytest

from printerp_bridge.adapters.prusalink import PrusaLinkAdapter
from tests.fixtures.fake_prusalink import FakePrusalink


def _make_adapter(port: int) -> PrusaLinkAdapter:
    return PrusaLinkAdapter(
        printer_id="pl-write-test",
        name="PrusaLink Write Test",
        host="127.0.0.1",
        port=port,
        api_key="test-api-key",
    )


def _set_active_job(fake: FakePrusalink) -> None:
    """Put an active job into the fake so pause/resume/cancel can discover a job id."""
    fake.state["printer"]["state"] = "PRINTING"
    fake.state["job"] = {
        "id": 42,
        "progress": 25.0,
        "time_remaining": 1800,
        "time_printing": 600,
    }


# ---------------------------------------------------------------------------
# upload_gcode
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_upload_gcode_returns_ok_and_fake_records_file():
    fake = FakePrusalink()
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
        a["action"] == "upload" and "my_model.gcode" in a.get("path", "")
        for a in fake.actions
    )


# ---------------------------------------------------------------------------
# start_job
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_start_job_returns_ok_and_fake_records_action():
    fake = FakePrusalink()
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
    fake = FakePrusalink()
    _set_active_job(fake)
    async with fake.serving() as port:
        adapter = _make_adapter(port)
        await adapter.connect()
        result = await adapter.pause()
        await adapter.disconnect()

    assert result.ok is True
    assert any(a["action"] == "pause" for a in fake.actions)


@pytest.mark.asyncio
async def test_pause_no_active_job_returns_ok_false():
    """When there is no active job, pause returns ControlResult(ok=False)."""
    fake = FakePrusalink()
    # state["job"] is None by default
    async with fake.serving() as port:
        adapter = _make_adapter(port)
        await adapter.connect()
        result = await adapter.pause()
        await adapter.disconnect()

    assert result.ok is False
    assert "no active job" in result.detail


# ---------------------------------------------------------------------------
# resume
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_resume_returns_ok_and_fake_records_action():
    fake = FakePrusalink()
    _set_active_job(fake)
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
    fake = FakePrusalink()
    _set_active_job(fake)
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
    fake = FakePrusalink()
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
    fake = FakePrusalink()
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
    fake = FakePrusalink()
    _set_active_job(fake)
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
    fake = FakePrusalink()
    _set_active_job(fake)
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
    fake = FakePrusalink()
    _set_active_job(fake)
    async with fake.serving() as port:
        adapter = _make_adapter(port)
        await adapter.connect()
        fake.force_failure = True
        result = await adapter.cancel()
        await adapter.disconnect()

    assert result.ok is False
    assert result.detail != ""
