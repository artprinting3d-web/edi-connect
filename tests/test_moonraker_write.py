"""Tests for MoonrakerAdapter write methods (Phase 3-C Task 4).

All assertions run against the in-process FakeMoonraker aiohttp server.
No real printer is involved.
"""
from __future__ import annotations

import os
import tempfile

import pytest

from printerp_bridge.adapters.moonraker import MoonrakerAdapter
from tests.fixtures.fake_moonraker import FakeMoonraker


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_adapter(port: int) -> MoonrakerAdapter:
    return MoonrakerAdapter(
        printer_id="p-write-test",
        name="Write Test Printer",
        host="127.0.0.1",
        port=port,
    )


# ---------------------------------------------------------------------------
# upload_gcode
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_upload_gcode_returns_ok_and_fake_records_filename():
    fake = FakeMoonraker()
    async with fake.serving() as port:
        adapter = _make_adapter(port)
        await adapter.connect()

        # Write a tiny temp file to upload
        with tempfile.NamedTemporaryFile(suffix=".gcode", delete=False) as fh:
            fh.write(b"; test gcode\nG28\n")
            tmp_path = fh.name

        try:
            result = await adapter.upload_gcode(tmp_path, "my_model.gcode")
        finally:
            os.unlink(tmp_path)
            await adapter.disconnect()

    assert result.ok is True
    assert result.detail != "" or result.printer_response is not None
    # Fake recorded the upload
    assert any(
        a["action"] == "upload" and a["filename"] == "my_model.gcode"
        for a in fake.actions
    )


# ---------------------------------------------------------------------------
# start_job
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_start_job_returns_ok_and_fake_records_filename():
    fake = FakeMoonraker()
    async with fake.serving() as port:
        adapter = _make_adapter(port)
        await adapter.connect()
        result = await adapter.start_job("my_model.gcode", job_id=42)
        await adapter.disconnect()

    assert result.ok is True
    assert any(
        a["action"] == "start" and a["filename"] == "my_model.gcode"
        for a in fake.actions
    )


# ---------------------------------------------------------------------------
# pause / resume / cancel
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_pause_returns_ok_and_fake_records_action():
    fake = FakeMoonraker()
    async with fake.serving() as port:
        adapter = _make_adapter(port)
        await adapter.connect()
        result = await adapter.pause()
        await adapter.disconnect()

    assert result.ok is True
    assert any(a["action"] == "pause" for a in fake.actions)


@pytest.mark.asyncio
async def test_resume_returns_ok_and_fake_records_action():
    fake = FakeMoonraker()
    async with fake.serving() as port:
        adapter = _make_adapter(port)
        await adapter.connect()
        result = await adapter.resume()
        await adapter.disconnect()

    assert result.ok is True
    assert any(a["action"] == "resume" for a in fake.actions)


@pytest.mark.asyncio
async def test_cancel_returns_ok_and_fake_records_action():
    fake = FakeMoonraker()
    async with fake.serving() as port:
        adapter = _make_adapter(port)
        await adapter.connect()
        result = await adapter.cancel()
        await adapter.disconnect()

    assert result.ok is True
    assert any(a["action"] == "cancel" for a in fake.actions)


# ---------------------------------------------------------------------------
# Failure path — adapter must NEVER raise; returns ControlResult(ok=False)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_upload_gcode_failure_returns_control_result_not_raise():
    """When the server returns 500, adapter returns ControlResult(ok=False) — no exception."""
    fake = FakeMoonraker()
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
    fake = FakeMoonraker()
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
    fake = FakeMoonraker()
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
    fake = FakeMoonraker()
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
    fake = FakeMoonraker()
    async with fake.serving() as port:
        adapter = _make_adapter(port)
        await adapter.connect()
        fake.force_failure = True
        result = await adapter.cancel()
        await adapter.disconnect()

    assert result.ok is False
    assert result.detail != ""
