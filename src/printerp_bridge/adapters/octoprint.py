"""OctoPrintAdapter — talks to OctoPrint via its REST API.

Reference: https://docs.octoprint.org/en/master/api/

OctoPrint is the de-facto open-source host for Marlin-based printers
(Ender 3, CR-10, Anycubic, etc.) and runs on a Raspberry Pi alongside
the printer over USB serial.

Strategy:
  1. connect() opens HTTP session + verifies via GET /api/version.
  2. Async polling loop: fetch /api/printer + /api/job in parallel each cycle,
     merge into unified TelemetryPoint, push to internal queue.
  3. stream_telemetry() yields from queue.

Polling rate: 1 Hz when printing, 0.2 Hz (5s) when idle.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, AsyncIterator

import aiohttp

from printerp_bridge.adapters.base import ControlResult, PrinterAdapter, TelemetryPoint

log = logging.getLogger(__name__)

# Map OctoPrint state.text → unified vocabulary
# Keys are lowercased + spaces stripped for case-insensitive matching
_STATE_MAP: dict[str, str] = {
    "operational":  "idle",
    "ready":        "idle",
    "cancelled":    "idle",
    "cancelling":   "idle",
    "finished":     "idle",
    "printing":     "printing",
    "paused":       "paused",
    "pausing":      "paused",
    "error":        "error",
    "offline":      "error",
    "closed":       "error",
    "closedorerror": "error",
}


def _map_state(text: str, flags: dict[str, Any] | None = None) -> str:
    """Map OctoPrint state.text (preferred) or flags (fallback) to unified vocabulary."""
    if text:
        mapped = _STATE_MAP.get(text.lower().replace(" ", ""))
        if mapped is not None:
            return mapped
    # Fallback to flags
    if flags:
        if flags.get("error"):
            return "error"
        if flags.get("printing"):
            return "printing"
        if flags.get("paused"):
            return "paused"
        if flags.get("operational") or flags.get("ready"):
            return "idle"
    return "unknown"


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


async def _safe_json(resp: aiohttp.ClientResponse) -> dict:
    """Return parsed JSON body or {} if body is not valid JSON."""
    try:
        return await resp.json(content_type=None)
    except Exception:
        return {}


class OctoPrintAdapter(PrinterAdapter):
    """OctoPrint adapter — read-only telemetry via REST polling.

    Lifecycle:
        adapter = OctoPrintAdapter(printer_id, name, host=..., port=..., api_key=...)
        await adapter.connect()
        async for point in adapter.stream_telemetry():
            # publish to MQTT
            ...
        await adapter.disconnect()
    """

    POLL_INTERVAL_PRINTING_S: float = 1.0
    POLL_INTERVAL_IDLE_S: float = 5.0
    HTTP_TIMEOUT_S: float = 10.0
    DNS_CACHE_TTL_S: int = 60

    def __init__(
        self,
        printer_id: str,
        name: str,
        host: str,
        port: int = 5000,
        api_key: str = "",
    ) -> None:
        super().__init__(printer_id, name)
        self.host = host
        self.port = port
        self.api_key = api_key
        self._session: aiohttp.ClientSession | None = None
        self._poll_task: asyncio.Task[None] | None = None
        self._update_queue: asyncio.Queue[TelemetryPoint | None] = asyncio.Queue()
        self._last_state: str = "idle"

    async def connect(self) -> None:
        """Open HTTP session and verify reachability via /api/version. Raise on failure."""
        connector = aiohttp.TCPConnector(ttl_dns_cache=self.DNS_CACHE_TTL_S)
        headers: dict[str, str] = {}
        if self.api_key:
            headers["X-Api-Key"] = self.api_key
        self._session = aiohttp.ClientSession(
            connector=connector,
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=self.HTTP_TIMEOUT_S),
        )

        try:
            async with self._session.get(self._url("/api/version")) as resp:
                resp.raise_for_status()
                info = await resp.json()
                log.info(
                    "OctoPrintAdapter[%s] connected to %s:%d (server=%s)",
                    self.printer_id, self.host, self.port, info.get("server"),
                )
        except Exception:
            await self._session.close()
            self._session = None
            raise

        self._poll_task = asyncio.create_task(self._poll_loop())

    async def disconnect(self) -> None:
        """Cancel poll loop and close the HTTP session cleanly."""
        if self._poll_task:
            self._poll_task.cancel()
            try:
                await self._poll_task
            except asyncio.CancelledError:
                pass
            self._poll_task = None
        if self._session:
            await self._session.close()
            self._session = None
        log.info("OctoPrintAdapter[%s] disconnected", self.printer_id)

    async def stream_telemetry(self) -> AsyncIterator[TelemetryPoint]:
        """Async generator. Raises ConnectionError if the poll loop terminates."""
        while True:
            point = await self._update_queue.get()
            if point is None:
                raise ConnectionError(
                    f"OctoPrintAdapter[{self.printer_id}] poll loop stopped"
                )
            yield point

    async def health_check(self) -> bool:
        """Returns True if /api/version responds with 200."""
        if not self._session:
            return False
        try:
            async with self._session.get(self._url("/api/version")) as resp:
                return resp.status == 200
        except Exception:
            return False

    def _url(self, path: str) -> str:
        return f"http://{self.host}:{self.port}{path}"

    # -------------------------------------------------------------------------
    # Write / control (Phase 3-C Task 5)
    # -------------------------------------------------------------------------

    async def upload_gcode(self, local_path: str, filename: str) -> ControlResult:
        """Upload a G-code file to OctoPrint via POST /api/files/local (multipart).

        Flags: select=false, print=false — caller controls start_job separately.
        """
        try:
            with open(local_path, "rb") as fh:
                form = aiohttp.FormData()
                form.add_field(
                    "file", fh, filename=filename,
                    content_type="application/octet-stream",
                )
                form.add_field("select", "false")
                form.add_field("print", "false")
                assert self._session is not None
                async with self._session.post(
                    self._url("/api/files/local"), data=form
                ) as resp:
                    body = await _safe_json(resp)
                    if resp.status not in (200, 201):
                        return ControlResult(False, f"upload HTTP {resp.status}", body)
                    return ControlResult(True, f"uploaded {filename}", body)
        except Exception as exc:  # noqa: BLE001
            return ControlResult(False, f"upload error: {exc}")

    async def start_job(
        self, remote_filename: str, job_id: int, ams_slot: int = -1
    ) -> ControlResult:
        """Start printing via POST /api/job {"command": "start"}.

        ams_slot is accepted for interface parity with CommandConsumer's
        adapter-agnostic dispatch (Task 7) — OctoPrint has no AMS concept,
        so it's ignored.
        """
        return await self._post_job_command({"command": "start"}, ok_detail=f"start_job job_id={job_id}")

    async def pause(self) -> ControlResult:
        """Pause current job via POST /api/job {"command":"pause","action":"pause"}."""
        return await self._post_job_command({"command": "pause", "action": "pause"}, ok_detail="paused")

    async def resume(self) -> ControlResult:
        """Resume current job via POST /api/job {"command":"pause","action":"resume"}."""
        return await self._post_job_command({"command": "pause", "action": "resume"}, ok_detail="resumed")

    async def cancel(self) -> ControlResult:
        """Cancel current job via POST /api/job {"command": "cancel"}."""
        return await self._post_job_command({"command": "cancel"}, ok_detail="cancelled")

    async def _post_job_command(self, payload: dict, ok_detail: str = "") -> ControlResult:
        """POST to /api/job; never raises — wraps errors into ControlResult."""
        try:
            assert self._session is not None
            async with self._session.post(
                self._url("/api/job"), json=payload
            ) as resp:
                body = await _safe_json(resp)
                if resp.status not in (200, 204):
                    return ControlResult(False, f"/api/job HTTP {resp.status}", body)
                return ControlResult(True, ok_detail, body or None)
        except Exception as exc:  # noqa: BLE001
            return ControlResult(False, f"/api/job error: {exc}")

    async def _poll_loop(self) -> None:
        """Background task: polls /api/printer + /api/job in parallel at adaptive rate."""
        try:
            await asyncio.sleep(0)  # yield once so cancel before first iter still hits finally
            while True:
                interval = (
                    self.POLL_INTERVAL_PRINTING_S
                    if self._last_state == "printing"
                    else self.POLL_INTERVAL_IDLE_S
                )
                try:
                    point = await self._fetch_status()
                    if point is not None:
                        self._last_state = point.state
                        self._update_queue.put_nowait(point)
                except aiohttp.ClientError as exc:
                    log.warning(
                        "OctoPrintAdapter[%s] poll failed: %s", self.printer_id, exc
                    )
                except Exception:
                    log.exception(
                        "OctoPrintAdapter[%s] poll unexpected error", self.printer_id
                    )
                await asyncio.sleep(interval)
        except asyncio.CancelledError:
            raise
        finally:
            # Sentinel so stream_telemetry consumers can detect end-of-stream
            try:
                self._update_queue.put_nowait(None)
            except Exception:
                pass

    async def _fetch_status(self) -> TelemetryPoint | None:
        """Fetch /api/printer + /api/job in parallel, return TelemetryPoint or None on auth failure."""
        assert self._session is not None
        try:
            printer_resp, job_resp = await asyncio.gather(
                self._session.get(self._url("/api/printer")),
                self._session.get(self._url("/api/job")),
            )
        except Exception:
            raise
        try:
            if printer_resp.status == 401 or job_resp.status == 401:
                log.error(
                    "OctoPrintAdapter[%s] auth failed — check api_key",
                    self.printer_id,
                )
                return None
            printer_resp.raise_for_status()
            job_resp.raise_for_status()
            printer_data = await printer_resp.json()
            job_data = await job_resp.json()
        finally:
            printer_resp.close()
            job_resp.close()

        return self._build_telemetry_point(printer_data, job_data)

    def _build_telemetry_point(
        self, printer: dict[str, Any], job: dict[str, Any]
    ) -> TelemetryPoint:
        """Map OctoPrint /api/printer + /api/job payloads to unified TelemetryPoint."""
        state_obj = printer.get("state") or {}
        text = state_obj.get("text", "") if isinstance(state_obj, dict) else ""
        flags = state_obj.get("flags") if isinstance(state_obj, dict) else None
        state = _map_state(text, flags)

        temps = printer.get("temperature") or {}
        tool0 = temps.get("tool0") or {}
        bed = temps.get("bed") or {}
        chamber = temps.get("chamber") or {}

        progress = job.get("progress") or {}
        completion = progress.get("completion")
        progress_pct: float | None = None
        if completion is not None:
            try:
                progress_pct = round(float(completion), 1)
            except (TypeError, ValueError):
                progress_pct = None

        time_remaining_s = progress.get("printTimeLeft")
        if time_remaining_s is not None:
            try:
                time_remaining_s = int(time_remaining_s)
            except (TypeError, ValueError):
                time_remaining_s = None

        return TelemetryPoint(
            ts=_now_iso(),
            printer_id=self.printer_id,
            state=state,
            progress_pct=progress_pct,
            extruder_temp_c=tool0.get("actual"),
            extruder_target_c=tool0.get("target"),
            bed_temp_c=bed.get("actual"),
            bed_target_c=bed.get("target"),
            chamber_temp_c=chamber.get("actual") if chamber else None,
            time_remaining_s=time_remaining_s,
        )
