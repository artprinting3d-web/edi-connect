"""A fake adapter that records control calls and always succeeds.

Used by test_command_roundtrip.py to prove the full cloud->bridge->cmd_ack->DB
chain WITHOUT any real printer.
"""
from __future__ import annotations

from typing import AsyncIterator

from printerp_bridge.adapters.base import ControlResult, PrinterAdapter, TelemetryPoint


class FakeControlAdapter(PrinterAdapter):
    def __init__(self, printer_id: str, name: str = "fake-control") -> None:
        super().__init__(printer_id, name)
        self.calls: list[tuple] = []

    async def connect(self) -> None: ...
    async def disconnect(self) -> None: ...

    async def stream_telemetry(self) -> AsyncIterator[TelemetryPoint]:  # type: ignore[override]
        if False:  # pragma: no cover - never yields
            yield  # type: ignore[unreachable]

    async def health_check(self) -> bool:
        return True

    async def upload_gcode(self, local_path: str, filename: str) -> ControlResult:
        self.calls.append(("upload_gcode", local_path, filename))
        return ControlResult(True, "uploaded")

    async def start_job(
        self, remote_filename: str, job_id: int, ams_slot: int = -1
    ) -> ControlResult:
        self.calls.append(("start_job", remote_filename, job_id, ams_slot))
        return ControlResult(True, "started")

    async def pause(self) -> ControlResult:
        self.calls.append(("pause",))
        return ControlResult(True, "paused")

    async def resume(self) -> ControlResult:
        self.calls.append(("resume",))
        return ControlResult(True, "resumed")

    async def cancel(self) -> ControlResult:
        self.calls.append(("cancel",))
        return ControlResult(True, "cancelled")
