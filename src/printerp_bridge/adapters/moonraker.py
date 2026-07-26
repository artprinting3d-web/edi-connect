"""MoonrakerAdapter — talks to Klipper/Moonraker via WebSocket JSON-RPC + REST.

Reference: https://moonraker.readthedocs.io/en/latest/external_api/

Strategy:
  1. connect() opens HTTP session + WebSocket.
  2. Subscribe via JSON-RPC `printer.objects.subscribe` to: extruder, heater_bed,
     print_stats, display_status, chamber (if present).
  3. Initial response includes snapshot of current values.
  4. Subsequent `notify_status_update` messages are partial diffs — we merge into
     local state and re-emit a unified TelemetryPoint.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, AsyncIterator

import aiohttp

from printerp_bridge.adapters.base import ControlResult, PrinterAdapter, TelemetryPoint

log = logging.getLogger(__name__)

# Moonraker print_stats.state -> our unified vocabulary
_STATE_MAP = {
    "standby": "idle",
    "printing": "printing",
    "paused": "paused",
    "complete": "idle",
    "cancelled": "idle",
    "error": "error",
}


def _map_state(moonraker_state: str) -> str:
    return _STATE_MAP.get(moonraker_state, "unknown")


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


async def _safe_json(resp: aiohttp.ClientResponse) -> dict:
    """Return parsed JSON body or {} if body is not valid JSON."""
    try:
        return await resp.json(content_type=None)
    except Exception:
        return {}


class MoonrakerAdapter(PrinterAdapter):
    """Klipper/Moonraker adapter — read-only telemetry stream.

    Phase 1c-A scope: subscribe + emit; no commands. Future phases add pause/cancel/upload.
    """

    SUBSCRIBE_OBJECTS = ["extruder", "heater_bed", "print_stats", "display_status"]

    def __init__(
        self,
        printer_id: str,
        name: str,
        host: str,
        port: int = 7125,
        api_key: str = "",
    ) -> None:
        super().__init__(printer_id, name)
        self.host = host
        self.port = port
        self.api_key = api_key

        self._session: aiohttp.ClientSession | None = None
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._jsonrpc_id = 0
        # Local cache of current printer state (merged from initial snapshot + updates)
        self._state_cache: dict[str, Any] = {}
        # Queue of new state snapshots, fed by the WS reader, consumed by stream_telemetry()
        self._update_queue: asyncio.Queue[TelemetryPoint] = asyncio.Queue()
        self._ws_reader_task: asyncio.Task | None = None

    # -------------------------------------------------------------------------
    # Lifecycle
    # -------------------------------------------------------------------------

    async def connect(self) -> None:
        connector = aiohttp.TCPConnector(ttl_dns_cache=60)
        self._session = aiohttp.ClientSession(
            connector=connector,
            headers={"X-Api-Key": self.api_key} if self.api_key else None,
            timeout=aiohttp.ClientTimeout(total=10),
        )

        # Verify REST is reachable
        async with self._session.get(self._rest_url("/printer/info")) as resp:
            resp.raise_for_status()
            info = await resp.json()
            log.info(
                "MoonrakerAdapter[%s] connected to %s:%d (info=%s)",
                self.printer_id, self.host, self.port, info.get("result", {}).get("state"),
            )

        # Open WebSocket
        self._ws = await self._session.ws_connect(
            f"ws://{self.host}:{self.port}/websocket",
            heartbeat=30,
        )

        # Subscribe to status objects
        await self._send_jsonrpc(
            "printer.objects.subscribe",
            {"objects": {obj: None for obj in self.SUBSCRIBE_OBJECTS}},
        )

        # Start background reader task
        self._ws_reader_task = asyncio.create_task(self._ws_reader_loop())

    async def disconnect(self) -> None:
        if self._ws_reader_task:
            self._ws_reader_task.cancel()
            try:
                await self._ws_reader_task
            except asyncio.CancelledError:
                pass
            self._ws_reader_task = None
        if self._ws:
            await self._ws.close()
            self._ws = None
        if self._session:
            await self._session.close()
            self._session = None
        log.info("MoonrakerAdapter[%s] disconnected", self.printer_id)

    # -------------------------------------------------------------------------
    # PrinterAdapter API
    # -------------------------------------------------------------------------

    async def stream_telemetry(self) -> AsyncIterator[TelemetryPoint]:
        """Async generator. Raises ConnectionError if WS reader stops."""
        while True:
            point = await self._update_queue.get()
            if point is None:
                raise ConnectionError(
                    f"MoonrakerAdapter[{self.printer_id}] WS connection lost"
                )
            yield point

    async def health_check(self) -> bool:
        return self._ws is not None and not self._ws.closed

    # -------------------------------------------------------------------------
    # Write / control (Phase 3-C)
    # -------------------------------------------------------------------------

    async def upload_gcode(self, local_path: str, filename: str) -> ControlResult:
        """Upload a G-code file to Moonraker's file storage."""
        try:
            with open(local_path, "rb") as fh:
                form = aiohttp.FormData()
                form.add_field(
                    "file", fh, filename=filename,
                    content_type="application/octet-stream",
                )
                form.add_field("root", "gcodes")
                async with self._session.post(
                    self._rest_url("/server/files/upload"), data=form
                ) as resp:
                    body = await _safe_json(resp)
                    if resp.status not in (200, 201):
                        return ControlResult(False, f"upload HTTP {resp.status}", body)
                    return ControlResult(True, "uploaded", body)
        except Exception as exc:  # noqa: BLE001
            return ControlResult(False, f"upload error: {exc}")

    async def start_job(
        self, remote_filename: str, job_id: int, ams_slot: int = -1
    ) -> ControlResult:
        """Start printing a file already on the printer.

        ams_slot is accepted for interface parity with CommandConsumer's
        adapter-agnostic dispatch (Task 7) — Moonraker/Klipper has no AMS
        concept, so it's ignored.
        """
        return await self._post_simple(
            "/printer/print/start",
            params={"filename": remote_filename},
            ok_detail=f"start_job job_id={job_id}",
        )

    async def pause(self) -> ControlResult:
        return await self._post_simple("/printer/print/pause", ok_detail="paused")

    async def resume(self) -> ControlResult:
        return await self._post_simple("/printer/print/resume", ok_detail="resumed")

    async def cancel(self) -> ControlResult:
        return await self._post_simple("/printer/print/cancel", ok_detail="cancelled")

    async def _post_simple(
        self,
        path: str,
        params: dict | None = None,
        ok_detail: str = "",
    ) -> ControlResult:
        """POST to a Moonraker REST endpoint; never raises — wraps errors into ControlResult."""
        try:
            async with self._session.post(
                self._rest_url(path), params=params
            ) as resp:
                body = await _safe_json(resp)
                if resp.status != 200:
                    return ControlResult(False, f"{path} HTTP {resp.status}", body)
                return ControlResult(True, ok_detail, body)
        except Exception as exc:  # noqa: BLE001
            return ControlResult(False, f"{path} error: {exc}")

    # -------------------------------------------------------------------------
    # Internals
    # -------------------------------------------------------------------------

    def _rest_url(self, path: str) -> str:
        return f"http://{self.host}:{self.port}{path}"

    async def _send_jsonrpc(self, method: str, params: dict | None = None) -> int:
        assert self._ws is not None
        self._jsonrpc_id += 1
        await self._ws.send_json(
            {
                "jsonrpc": "2.0",
                "id": self._jsonrpc_id,
                "method": method,
                "params": params or {},
            }
        )
        return self._jsonrpc_id

    async def _ws_reader_loop(self) -> None:
        assert self._ws is not None
        try:
            async for msg in self._ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    self._handle_ws_message(msg.json())
                elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                    break
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("MoonrakerAdapter[%s] WS reader crashed", self.printer_id)
        finally:
            # Wake up stream_telemetry consumer so it can detect end-of-stream
            try:
                self._update_queue.put_nowait(None)  # type: ignore[arg-type]
            except Exception:
                pass

    def _handle_ws_message(self, msg: dict) -> None:
        # Two flavors we care about:
        # 1. JSON-RPC response to our subscribe call: {result: {status: {...}}}
        # 2. Server-pushed update: {method: "notify_status_update", params: [status, eventtime]}
        if "result" in msg and isinstance(msg["result"], dict):
            status = msg["result"].get("status")
            if isinstance(status, dict):
                self._merge_and_emit(status)
        elif msg.get("method") == "notify_status_update":
            params = msg.get("params", [])
            if params and isinstance(params[0], dict):
                self._merge_and_emit(params[0])

    def _merge_and_emit(self, partial: dict) -> None:
        """Merge partial status into local cache, build a TelemetryPoint, enqueue."""
        for key, sub in partial.items():
            if isinstance(sub, dict):
                current = self._state_cache.setdefault(key, {})
                current.update(sub)

        point = self._build_telemetry_point()
        # Non-blocking put — queue is unbounded
        self._update_queue.put_nowait(point)

    def _build_telemetry_point(self) -> TelemetryPoint:
        extruder = self._state_cache.get("extruder", {})
        bed = self._state_cache.get("heater_bed", {})
        print_stats = self._state_cache.get("print_stats", {})
        display = self._state_cache.get("display_status", {})

        progress_raw = display.get("progress")
        progress_pct = round(float(progress_raw) * 100, 1) if progress_raw is not None else None

        # Compute time_remaining from print_duration + progress (rough estimate)
        time_remaining_s = None
        pd = print_stats.get("print_duration") or 0
        # Need at least 60s of print + 1% progress for a stable ETA
        if pd >= 60 and progress_pct is not None and progress_pct >= 1.0:
            total = pd / (progress_pct / 100)
            time_remaining_s = int(max(0, total - pd))

        return TelemetryPoint(
            ts=_now_iso(),
            printer_id=self.printer_id,
            state=_map_state(print_stats.get("state", "")),
            progress_pct=progress_pct,
            extruder_temp_c=extruder.get("temperature"),
            extruder_target_c=extruder.get("target"),
            bed_temp_c=bed.get("temperature"),
            bed_target_c=bed.get("target"),
            time_remaining_s=time_remaining_s,
        )
