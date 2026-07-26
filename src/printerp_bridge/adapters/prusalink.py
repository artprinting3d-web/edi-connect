"""PrusaLinkAdapter — talks to Prusa MK3S+/MK4/XL/Mini via PrusaLink REST API.

Reference: https://github.com/prusa3d/Prusa-Link-Web/blob/master/spec/openapi.yaml

Strategy:
  1. connect() opens HTTP session + verifies via GET /api/version (no auth).
  2. Async polling loop: GET /api/v1/status every poll_interval_s, emit
     unified TelemetryPoint to the internal queue.
  3. stream_telemetry() consumes from queue.

Polling rate adapts to state: 1 Hz when printing, 5 s (0.2 Hz) when idle.
This matches parent spec section telemetry-rate (1 Hz / 0.2 Hz).
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, AsyncIterator

import aiohttp

from printerp_bridge.adapters.base import ControlResult, PrinterAdapter, TelemetryPoint

log = logging.getLogger(__name__)

_STATE_MAP: dict[str, str] = {
    "IDLE":      "idle",
    "READY":     "idle",
    "BUSY":      "idle",
    "PRINTING":  "printing",
    "PAUSED":    "paused",
    "FINISHED":  "idle",
    "STOPPED":   "idle",
    "ERROR":     "error",
    "ATTENTION": "error",
}


def _map_state(prusa_state: str) -> str:
    return _STATE_MAP.get(prusa_state.upper() if prusa_state else "", "unknown")


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


_UPLOAD_STORAGE = "usb"  # PrusaLink v1 storage root used for uploads


async def _safe_json(resp: aiohttp.ClientResponse) -> dict:
    """Return parsed JSON body or {} if body is not valid JSON."""
    try:
        return await resp.json(content_type=None)
    except Exception:
        return {}


class PrusaLinkAdapter(PrinterAdapter):
    """PrusaLink adapter — telemetry (read) + control (write) via REST.

    Lifecycle:
        adapter = PrusaLinkAdapter(printer_id, name, host=..., port=..., api_key=...)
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
        port: int = 80,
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

        # Verify reachable via /api/version (no auth required in real PrusaLink)
        try:
            async with self._session.get(self._url("/api/version")) as resp:
                resp.raise_for_status()
                info = await resp.json()
                log.info(
                    "PrusaLinkAdapter[%s] connected to %s:%d (server=%s, hostname=%s)",
                    self.printer_id, self.host, self.port,
                    info.get("server"), info.get("hostname"),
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
        log.info("PrusaLinkAdapter[%s] disconnected", self.printer_id)

    async def stream_telemetry(self) -> AsyncIterator[TelemetryPoint]:
        """Async generator. Raises ConnectionError if the poll loop terminates."""
        while True:
            point = await self._update_queue.get()
            if point is None:
                raise ConnectionError(
                    f"PrusaLinkAdapter[{self.printer_id}] poll loop stopped"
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
        """Upload a G-code file to PrusaLink via PUT /api/v1/files/{storage}/{path}.

        PrusaLink uses a PUT with the raw binary body (not multipart).
        The ``Print-After-Upload`` header can optionally trigger autostart;
        we leave it unset so the caller controls start_job separately.
        """
        try:
            with open(local_path, "rb") as fh:
                data = fh.read()
            url = self._url(f"/api/v1/files/{_UPLOAD_STORAGE}/{filename}")
            assert self._session is not None
            async with self._session.put(
                url,
                data=data,
                headers={"Content-Type": "application/octet-stream"},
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
        """Start printing a file via POST /api/v1/job.

        PrusaLink v1 API: POST /api/v1/job with JSON body
        {"command": "start", "path": "<filename>", "storage": "<storage>"}.

        ams_slot is accepted for interface parity with CommandConsumer's
        adapter-agnostic dispatch (Task 7) — PrusaLink has no AMS concept,
        so it's ignored.
        """
        try:
            assert self._session is not None
            async with self._session.post(
                self._url("/api/v1/job"),
                json={"command": "start", "path": remote_filename, "storage": _UPLOAD_STORAGE},
            ) as resp:
                body = await _safe_json(resp)
                if resp.status not in (200, 201):
                    return ControlResult(False, f"start_job HTTP {resp.status}", body)
                return ControlResult(True, f"start_job job_id={job_id}", body)
        except Exception as exc:  # noqa: BLE001
            return ControlResult(False, f"start_job error: {exc}")

    async def _get_active_job_id(self) -> tuple[int | None, ControlResult | None]:
        """Fetch the current job id from GET /api/v1/job.

        Returns (job_id, None) on success or (None, ControlResult) on failure.
        """
        try:
            assert self._session is not None
            async with self._session.get(self._url("/api/v1/job")) as resp:
                if resp.status == 404:
                    return None, ControlResult(False, "no active job")
                body = await _safe_json(resp)
                if resp.status != 200:
                    return None, ControlResult(False, f"get_job HTTP {resp.status}", body)
                job_id = body.get("id")
                if job_id is None:
                    return None, ControlResult(False, "no active job")
                return int(job_id), None
        except Exception as exc:  # noqa: BLE001
            return None, ControlResult(False, f"get_job error: {exc}")

    async def pause(self) -> ControlResult:
        """Pause current job via PUT /api/v1/job/{id} {"action": "pause"}."""
        job_id, err = await self._get_active_job_id()
        if err is not None:
            return err
        try:
            assert self._session is not None
            async with self._session.put(
                self._url(f"/api/v1/job/{job_id}"),
                json={"action": "pause"},
            ) as resp:
                body = await _safe_json(resp)
                if resp.status not in (200, 204):
                    return ControlResult(False, f"pause HTTP {resp.status}", body)
                return ControlResult(True, "paused")
        except Exception as exc:  # noqa: BLE001
            return ControlResult(False, f"pause error: {exc}")

    async def resume(self) -> ControlResult:
        """Resume current job via PUT /api/v1/job/{id} {"action": "resume"}."""
        job_id, err = await self._get_active_job_id()
        if err is not None:
            return err
        try:
            assert self._session is not None
            async with self._session.put(
                self._url(f"/api/v1/job/{job_id}"),
                json={"action": "resume"},
            ) as resp:
                body = await _safe_json(resp)
                if resp.status not in (200, 204):
                    return ControlResult(False, f"resume HTTP {resp.status}", body)
                return ControlResult(True, "resumed")
        except Exception as exc:  # noqa: BLE001
            return ControlResult(False, f"resume error: {exc}")

    async def cancel(self) -> ControlResult:
        """Cancel current job via DELETE /api/v1/job/{id}."""
        job_id, err = await self._get_active_job_id()
        if err is not None:
            return err
        try:
            assert self._session is not None
            async with self._session.delete(
                self._url(f"/api/v1/job/{job_id}"),
            ) as resp:
                body = await _safe_json(resp)
                if resp.status not in (200, 204):
                    return ControlResult(False, f"cancel HTTP {resp.status}", body)
                return ControlResult(True, "cancelled")
        except Exception as exc:  # noqa: BLE001
            return ControlResult(False, f"cancel error: {exc}")

    async def _poll_loop(self) -> None:
        """Background task: polls /api/v1/status at adaptive rate, enqueues TelemetryPoints."""
        try:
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
                        "PrusaLinkAdapter[%s] poll failed: %s", self.printer_id, exc
                    )
                except Exception:
                    log.exception(
                        "PrusaLinkAdapter[%s] poll unexpected error", self.printer_id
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
        """Fetch /api/v1/status and return a TelemetryPoint, or None on auth failure."""
        assert self._session is not None
        async with self._session.get(self._url("/api/v1/status")) as resp:
            if resp.status == 401:
                log.error(
                    "PrusaLinkAdapter[%s] auth failed — check api_key",
                    self.printer_id,
                )
                return None
            resp.raise_for_status()
            data = await resp.json()
        return self._build_telemetry_point(data)

    def _build_telemetry_point(self, data: dict[str, Any]) -> TelemetryPoint:
        """Map PrusaLink /api/v1/status payload to unified TelemetryPoint."""
        printer = data.get("printer", {})
        job = data.get("job") or {}

        progress_raw = job.get("progress")
        # PrusaLink reports progress already as percentage (0-100),
        # unlike Moonraker which uses 0.0-1.0.
        progress_pct: float | None = None
        if progress_raw is not None:
            try:
                progress_pct = round(float(progress_raw), 1)
            except (TypeError, ValueError):
                progress_pct = None

        time_remaining_s = job.get("time_remaining")
        if time_remaining_s is not None:
            try:
                time_remaining_s = int(time_remaining_s)
            except (TypeError, ValueError):
                time_remaining_s = None

        fan_raw = printer.get("fan_print")
        fan_pct: int | None = None
        if fan_raw is not None:
            try:
                fan_pct = int(fan_raw)
            except (TypeError, ValueError):
                fan_pct = None

        speed_raw = printer.get("speed")
        feed_rate_pct: int | None = None
        if speed_raw is not None:
            try:
                feed_rate_pct = int(speed_raw)
            except (TypeError, ValueError):
                feed_rate_pct = None

        return TelemetryPoint(
            ts=_now_iso(),
            printer_id=self.printer_id,
            state=_map_state(printer.get("state", "")),
            progress_pct=progress_pct,
            extruder_temp_c=printer.get("temp_nozzle"),
            extruder_target_c=printer.get("target_nozzle"),
            bed_temp_c=printer.get("temp_bed"),
            bed_target_c=printer.get("target_bed"),
            time_remaining_s=time_remaining_s,
            fan_pct=fan_pct,
            feed_rate_pct=feed_rate_pct,
        )
