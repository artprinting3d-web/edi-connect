"""Abstract base class for printer protocol adapters + TelemetryPoint dataclass."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, AsyncIterator


@dataclass
class TelemetryPoint:
    """Unified telemetry shape across all printer protocols.

    Adapters map their protocol-specific fields into this dataclass.
    Optional fields default to None and are omitted from to_dict() output
    when unset (keeps payloads compact).
    """

    ts: str
    printer_id: str
    state: str  # "idle" | "printing" | "paused" | "error" | "cooldown" | "starting"

    progress_pct: float | None = None
    layer_current: int | None = None
    layer_total: int | None = None
    extruder_temp_c: float | None = None
    extruder_target_c: float | None = None
    bed_temp_c: float | None = None
    bed_target_c: float | None = None
    chamber_temp_c: float | None = None
    time_remaining_s: int | None = None
    filament_used_mm: float | None = None
    fan_pct: int | None = None
    feed_rate_pct: int | None = None
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "ts": self.ts,
            "printer_id": self.printer_id,
            "state": self.state,
        }
        if self.progress_pct is not None:
            out["progress_pct"] = self.progress_pct
        if self.layer_current is not None or self.layer_total is not None:
            out["layer"] = {
                "current": self.layer_current,
                "total": self.layer_total,
            }
        if self.extruder_temp_c is not None or self.extruder_target_c is not None:
            out["extruder"] = {
                "temp_c": self.extruder_temp_c,
                "target_c": self.extruder_target_c,
            }
        if self.bed_temp_c is not None or self.bed_target_c is not None:
            out["bed"] = {
                "temp_c": self.bed_temp_c,
                "target_c": self.bed_target_c,
            }
        if self.chamber_temp_c is not None:
            out["chamber"] = {"temp_c": self.chamber_temp_c}
        if self.time_remaining_s is not None:
            out["time_remaining_s"] = self.time_remaining_s
        if self.filament_used_mm is not None:
            out["filament_used_mm"] = self.filament_used_mm
        if self.fan_pct is not None:
            out["fan_pct"] = self.fan_pct
        if self.feed_rate_pct is not None:
            out["feed_rate_pct"] = self.feed_rate_pct
        if self.errors:
            out["errors"] = self.errors
        return out


@dataclass
class ControlResult:
    """Result of a write/control operation. Serialized into the cmd_ack payload."""

    ok: bool
    detail: str = ""
    printer_response: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"ok": self.ok, "detail": self.detail}
        if self.printer_response is not None:
            out["printer_response"] = self.printer_response
        return out


class PrinterAdapter(ABC):
    """Abstract base for all printer protocol adapters.

    Implementations: MoonrakerAdapter (Phase 1c-A), PrusaLinkAdapter (Phase 1c+),
    OctoPrintAdapter (Phase 1c+), BambuLanAdapter (Phase 1d+).

    Lifecycle:
        adapter = MoonrakerAdapter(printer_id, name, host=..., port=...)
        await adapter.connect()
        async for point in adapter.stream_telemetry():
            # publish to MQTT
            ...
        await adapter.disconnect()
    """

    def __init__(self, printer_id: str, name: str) -> None:
        self.printer_id = printer_id
        self.name = name

    @abstractmethod
    async def connect(self) -> None:
        """Establish connection (HTTP session + WebSocket). Raise on failure."""

    @abstractmethod
    async def disconnect(self) -> None:
        """Clean shutdown (close sockets, cancel tasks)."""

    @abstractmethod
    def stream_telemetry(self) -> AsyncIterator[TelemetryPoint]:
        """Async generator yielding TelemetryPoint per state update.

        Adapter is responsible for buffering / sampling per its native rate;
        the TelemetryBatcher downstream re-aggregates to 5s windows.
        """

    @abstractmethod
    async def health_check(self) -> bool:
        """Returns True if connection is healthy. Called periodically by orchestrator."""

    # --- Write / control surface (Phase 3-C) ---------------------------------
    # Concrete defaults raise NotImplementedError so adapters without write
    # support keep working read-only until each one overrides these.

    async def upload_gcode(self, local_path: str, filename: str) -> "ControlResult":
        """Upload a downloaded G-code file to the printer's storage."""
        raise NotImplementedError(f"{type(self).__name__} has no upload_gcode")

    async def start_job(
        self, remote_filename: str, job_id: int, ams_slot: int = -1
    ) -> "ControlResult":
        """Start printing a file already uploaded to the printer.

        ams_slot: AMS tray index to feed from (Bambu-style multi-material
        units); -1 means "no AMS selection" (external spool / single
        material). Adapters without an AMS concept simply ignore it —
        the parameter exists here so CommandConsumer's dispatch stays
        adapter-agnostic (see command_consumer.py's start_job branch).
        """
        raise NotImplementedError(f"{type(self).__name__} has no start_job")

    async def pause(self) -> "ControlResult":
        raise NotImplementedError(f"{type(self).__name__} has no pause")

    async def resume(self) -> "ControlResult":
        raise NotImplementedError(f"{type(self).__name__} has no resume")

    async def cancel(self) -> "ControlResult":
        raise NotImplementedError(f"{type(self).__name__} has no cancel")

    async def home(self) -> "ControlResult":
        """Home all axes. Only adapters on a privileged channel (e.g. Bambu
        Cloud) can do this; LAN-only adapters return not-supported because
        recent Bambu firmware blocks arbitrary G-code over the local MQTT."""
        raise NotImplementedError(f"{type(self).__name__} has no home")

    async def custom_gcode(self, gcode: str) -> "ControlResult":
        """Send raw G-code line(s) to the printer (jog moves, M104/M140 temps).

        Default: not supported. Adapters that expose a gcode channel override
        this (Bambu LAN ``gcode_line`` — subject to firmware LAN permissions,
        see home() note; Moonraker ``printer/gcode/script``)."""
        raise NotImplementedError(f"{type(self).__name__} has no custom_gcode")

    async def set_light(self, on: bool) -> "ControlResult":
        """Toggle a printer light (Bambu chamber light). Default: not supported.
        Bambu's light is a *system* MQTT command (ledctrl), not gcode — hence a
        first-class method rather than a custom_gcode string."""
        raise NotImplementedError(f"{type(self).__name__} has no set_light")

    async def change_filament(
        self, load: bool, ams_id: int, slot_id: int, old_temp: int, new_temp: int
    ) -> "ControlResult":
        """AMS filament load (load=True) / unload (load=False). Default: not
        supported. Bambu uses a dedicated ``ams_change_filament`` print command
        with real firmware feedback — NOT raw M620/M621 gcode, which lacks the
        slicer-computed purge/travel context and can jam the extruder."""
        raise NotImplementedError(f"{type(self).__name__} has no change_filament")

    async def list_sdcard(self, path: str = "/sdcard") -> "ControlResult":
        """List files on the printer's onboard storage. Default: not supported.
        Result files land in ControlResult.printer_response['files']."""
        raise NotImplementedError(f"{type(self).__name__} has no list_sdcard")
