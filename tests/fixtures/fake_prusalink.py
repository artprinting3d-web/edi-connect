"""Mock PrusaLink server for adapter tests.

Implements just enough of the PrusaLink REST API for our PrusaLinkAdapter
unit tests. NOT a complete PrusaLink simulation.

Endpoints simulated (read):
    GET  /api/version             -> {"server":"2.1.4","hostname":"prusa-test", ...}
    GET  /api/v1/status           -> current printer+job state (tests mutate self.state)

Endpoints simulated (write, Phase 3-C):
    GET    /api/v1/job                           -> current job id (or 404 if none)
    PUT    /api/v1/files/{storage}/{path}        -> upload gcode (raw body)
    POST   /api/v1/job                           -> start job {"command":"start","path":...}
    PUT    /api/v1/job/{id}                      -> pause/resume {"action":"pause"|"resume"}
    DELETE /api/v1/job/{id}                      -> cancel

Usage:
    fake = FakePrusalink()
    async with fake.serving() as port:
        adapter = PrusaLinkAdapter(printer_id="x", name="y", host="127.0.0.1", port=port, api_key="test-key")
        ...
"""
from __future__ import annotations

import contextlib
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

from aiohttp import web


@dataclass
class FakePrusalink:
    """In-memory PrusaLink stub. Tests can mutate `state` to simulate printer changes."""

    state: dict[str, Any] = field(default_factory=lambda: {
        "printer": {
            "state": "IDLE",
            "temp_nozzle": 25.0, "target_nozzle": 0.0,
            "temp_bed":    24.5, "target_bed":    0.0,
            "axis_z": 0.0, "flow": 100, "speed": 100,
        },
        "job": None,  # null when no print active
    })
    api_key_required: str = "test-api-key"
    auth_failures: list[str] = field(default_factory=list)

    # Records every write action: list of dicts {"action": str, ...extra}
    actions: list[dict[str, Any]] = field(default_factory=list)

    # Set to True to make the NEXT write endpoint return HTTP 500
    force_failure: bool = False

    def _maybe_force_fail(self) -> web.Response | None:
        """If force_failure is set, clear it and return a 500 response."""
        if self.force_failure:
            self.force_failure = False
            return web.Response(status=500, text="forced failure")
        return None

    async def _check_auth(self, request: web.Request) -> web.Response | None:
        api_key = request.headers.get("X-Api-Key")
        if api_key != self.api_key_required:
            self.auth_failures.append(api_key or "<missing>")
            return web.json_response({"error": "Unauthorized"}, status=401)
        return None

    async def _handle_version(self, request: web.Request) -> web.Response:
        # /api/version doesn't require auth in real PrusaLink
        return web.json_response({
            "api": "2.0.0",
            "server": "2.1.4-mock",
            "text": "PrusaLink",
            "hostname": "prusa-test",
            "capabilities": {"upload-by-put": True},
        })

    async def _handle_status_v1(self, request: web.Request) -> web.Response:
        err = await self._check_auth(request)
        if err is not None:
            return err
        return web.json_response(self.state)

    # ------------------------------------------------------------------
    # Write endpoints (Phase 3-C)
    # ------------------------------------------------------------------

    async def _handle_get_job(self, request: web.Request) -> web.Response:
        err = await self._check_auth(request)
        if err is not None:
            return err
        job = self.state.get("job")
        if job is None:
            return web.json_response({"error": "no active job"}, status=404)
        return web.json_response(job)

    async def _handle_upload(self, request: web.Request) -> web.Response:
        err = await self._check_auth(request)
        if err is not None:
            return err
        fail = self._maybe_force_fail()
        if fail is not None:
            return fail
        storage = request.match_info["storage"]
        path = request.match_info["path"]
        body = await request.read()
        self.actions.append({"action": "upload", "storage": storage, "path": path, "size": len(body)})
        return web.json_response({"name": path, "size": len(body)}, status=201)

    async def _handle_start_job(self, request: web.Request) -> web.Response:
        err = await self._check_auth(request)
        if err is not None:
            return err
        fail = self._maybe_force_fail()
        if fail is not None:
            return fail
        data = await request.json()
        self.actions.append({"action": "start", "path": data.get("path", "")})
        return web.json_response({"job": {"id": 2}}, status=201)

    async def _handle_job_action(self, request: web.Request) -> web.Response:
        """PUT /api/v1/job/{id} — pause or resume."""
        err = await self._check_auth(request)
        if err is not None:
            return err
        fail = self._maybe_force_fail()
        if fail is not None:
            return fail
        data = await request.json()
        action = data.get("action", "")
        self.actions.append({"action": action, "job_id": request.match_info["id"]})
        return web.json_response({}, status=204)

    async def _handle_cancel(self, request: web.Request) -> web.Response:
        """DELETE /api/v1/job/{id} — cancel."""
        err = await self._check_auth(request)
        if err is not None:
            return err
        fail = self._maybe_force_fail()
        if fail is not None:
            return fail
        self.actions.append({"action": "cancel", "job_id": request.match_info["id"]})
        return web.json_response({}, status=204)

    @contextlib.asynccontextmanager
    async def serving(self) -> AsyncIterator[int]:
        """Start the mock server on a random local port; yields the port number."""
        app = web.Application()
        # Read endpoints
        app.router.add_get("/api/version", self._handle_version)
        app.router.add_get("/api/v1/status", self._handle_status_v1)
        # Write endpoints (Phase 3-C)
        app.router.add_get("/api/v1/job", self._handle_get_job)
        app.router.add_put("/api/v1/files/{storage}/{path}", self._handle_upload)
        app.router.add_post("/api/v1/job", self._handle_start_job)
        app.router.add_put("/api/v1/job/{id}", self._handle_job_action)
        app.router.add_delete("/api/v1/job/{id}", self._handle_cancel)

        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, host="127.0.0.1", port=0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        try:
            yield port
        finally:
            await runner.cleanup()
