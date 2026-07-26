"""Mock OctoPrint server for adapter tests.

Implements just enough of the OctoPrint REST API for our OctoPrintAdapter
unit tests. NOT a complete OctoPrint simulation.

Endpoints simulated (read):
    GET  /api/version             -> {"server":"1.10.2-mock", ...}
    GET  /api/printer             -> nested state + temperature dict
    GET  /api/job                 -> job + progress (always present)

Endpoints simulated (write, Phase 3-C):
    POST /api/files/local         -> multipart upload (file + select=false + print=false)
    POST /api/job                 -> start/pause/resume/cancel via command JSON
"""
from __future__ import annotations

import contextlib
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

from aiohttp import web


@dataclass
class FakeOctoPrint:
    """In-memory OctoPrint stub. Tests can mutate `state` to simulate printer changes."""

    state: dict[str, Any] = field(default_factory=lambda: {
        "printer": {
            "state": {
                "text": "Operational",
                "flags": {
                    "operational": True, "printing": False, "paused": False,
                    "error": False, "ready": True, "closedOrError": False,
                },
            },
            "temperature": {
                "tool0": {"actual": 25.0, "target": 0.0, "offset": 0},
                "bed":   {"actual": 24.5, "target": 0.0, "offset": 0},
            },
        },
        "job": {
            "state": "Operational",
            "job": {"file": {"name": None, "size": None}, "estimatedPrintTime": None, "filament": None},
            "progress": {"completion": None, "filepos": None, "printTime": None, "printTimeLeft": None},
        },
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
        # /api/version doesn't require auth in real OctoPrint
        return web.json_response({
            "api": "0.1",
            "server": "1.10.2-mock",
            "text": "OctoPrint 1.10.2-mock",
        })

    async def _handle_printer(self, request: web.Request) -> web.Response:
        err = await self._check_auth(request)
        if err is not None:
            return err
        return web.json_response(self.state["printer"])

    async def _handle_job_get(self, request: web.Request) -> web.Response:
        err = await self._check_auth(request)
        if err is not None:
            return err
        return web.json_response(self.state["job"])

    # ------------------------------------------------------------------
    # Write endpoints (Phase 3-C)
    # ------------------------------------------------------------------

    async def _handle_files_upload(self, request: web.Request) -> web.Response:
        """POST /api/files/local — multipart upload."""
        err = await self._check_auth(request)
        if err is not None:
            return err
        fail = self._maybe_force_fail()
        if fail is not None:
            return fail

        reader = await request.multipart()
        filename = "unknown"
        async for part in reader:
            if part.name == "file":
                filename = part.filename or "unknown"
                await part.read()

        self.actions.append({"action": "upload", "filename": filename})
        return web.json_response({
            "files": {
                "local": {
                    "name": filename,
                    "origin": "local",
                    "refs": {"resource": f"/api/files/local/{filename}"},
                }
            },
            "done": True,
        }, status=201)

    async def _handle_job_post(self, request: web.Request) -> web.Response:
        """POST /api/job — start / pause / resume / cancel."""
        err = await self._check_auth(request)
        if err is not None:
            return err
        fail = self._maybe_force_fail()
        if fail is not None:
            return fail

        data = await request.json()
        command = data.get("command", "")
        if command == "start":
            self.actions.append({"action": "start"})
        elif command == "pause":
            action = data.get("action", "pause")  # "pause" or "resume"
            self.actions.append({"action": action})
        elif command == "cancel":
            self.actions.append({"action": "cancel"})
        else:
            return web.json_response({"error": f"unknown command: {command}"}, status=400)

        return web.Response(status=204)

    @contextlib.asynccontextmanager
    async def serving(self) -> AsyncIterator[int]:
        """Start the mock server on a random local port; yields the port number."""
        app = web.Application()
        # Read endpoints
        app.router.add_get("/api/version", self._handle_version)
        app.router.add_get("/api/printer", self._handle_printer)
        app.router.add_get("/api/job", self._handle_job_get)
        # Write endpoints (Phase 3-C)
        app.router.add_post("/api/files/local", self._handle_files_upload)
        app.router.add_post("/api/job", self._handle_job_post)

        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, host="127.0.0.1", port=0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        try:
            yield port
        finally:
            await runner.cleanup()
