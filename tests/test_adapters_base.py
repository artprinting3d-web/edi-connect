"""Contract tests for the abstract PrinterAdapter base class."""
from __future__ import annotations

import asyncio
import json
import pytest

from printerp_bridge.adapters.base import PrinterAdapter, TelemetryPoint


def test_telemetry_point_to_json_includes_required_fields():
    p = TelemetryPoint(
        ts="2026-05-17T13:00:00Z",
        printer_id="m-001",
        state="printing",
        progress_pct=47.3,
        layer_current=142,
        layer_total=312,
        extruder_temp_c=215.2,
        extruder_target_c=215.0,
        bed_temp_c=60.1,
        bed_target_c=60.0,
        time_remaining_s=4520,
    )
    d = p.to_dict()
    assert d["ts"] == "2026-05-17T13:00:00Z"
    assert d["printer_id"] == "m-001"
    assert d["state"] == "printing"
    assert d["progress_pct"] == 47.3
    assert d["layer"] == {"current": 142, "total": 312}
    assert d["extruder"] == {"temp_c": 215.2, "target_c": 215.0}
    assert d["bed"] == {"temp_c": 60.1, "target_c": 60.0}
    assert d["time_remaining_s"] == 4520


def test_telemetry_point_optional_fields_omitted_when_none():
    p = TelemetryPoint(
        ts="2026-05-17T13:00:00Z",
        printer_id="m-001",
        state="idle",
    )
    d = p.to_dict()
    # Required fields present
    assert d["state"] == "idle"
    # Optional sections absent when not set
    assert "layer" not in d
    assert "extruder" not in d
    assert "bed" not in d
    assert "chamber" not in d
    assert d.get("progress_pct") is None or d.get("progress_pct") == 0


def test_telemetry_point_json_serializable():
    p = TelemetryPoint(ts="t", printer_id="p", state="idle", extruder_temp_c=25.0)
    s = json.dumps(p.to_dict())
    assert "extruder" in s


def test_printer_adapter_is_abstract():
    """PrinterAdapter cannot be instantiated directly."""
    with pytest.raises(TypeError):
        PrinterAdapter(printer_id="x", name="y")  # type: ignore[abstract]


def test_printer_adapter_subclass_must_implement_required_methods():
    """Subclass missing methods raises at instantiation."""

    class Incomplete(PrinterAdapter):
        pass

    with pytest.raises(TypeError):
        Incomplete(printer_id="x", name="y")  # type: ignore[abstract]


@pytest.mark.asyncio
async def test_printer_adapter_subclass_with_all_methods_works():
    class Fake(PrinterAdapter):
        async def connect(self) -> None:
            self.connected = True

        async def disconnect(self) -> None:
            self.connected = False

        async def stream_telemetry(self):
            yield TelemetryPoint(ts="2026-05-17T13:00:00Z", printer_id=self.printer_id, state="idle")

        async def health_check(self) -> bool:
            return True

    f = Fake(printer_id="x", name="y")
    await f.connect()
    assert f.connected is True

    async for point in f.stream_telemetry():
        assert point.printer_id == "x"
        break

    assert await f.health_check() is True
    await f.disconnect()
    assert f.connected is False


# ---------------------------------------------------------------------------
# Phase 3-C: write surface tests
# ---------------------------------------------------------------------------

from printerp_bridge.adapters.base import ControlResult  # noqa: E402


class _ReadOnlyAdapter(PrinterAdapter):
    """An adapter that implements only the read methods (like the pre-3-C ones)."""
    async def connect(self): ...
    async def disconnect(self): ...
    def stream_telemetry(self): ...
    async def health_check(self) -> bool: return True


@pytest.mark.asyncio
async def test_write_methods_default_to_notimplemented():
    a = _ReadOnlyAdapter("p1", "Printer 1")
    for coro in (
        a.upload_gcode("/tmp/x.gcode", "x.gcode"),
        a.start_job("x.gcode", 123),
        a.pause(),
        a.resume(),
        a.cancel(),
    ):
        with pytest.raises(NotImplementedError):
            await coro


def test_control_result_shape():
    r = ControlResult(ok=True, detail="started", printer_response={"k": "v"})
    assert r.ok is True
    assert r.to_dict() == {"ok": True, "detail": "started", "printer_response": {"k": "v"}}
    r2 = ControlResult(ok=False, detail="boom")
    assert r2.to_dict() == {"ok": False, "detail": "boom"}
