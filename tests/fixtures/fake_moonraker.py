"""Mock Moonraker server for adapter tests.

Implements just enough of the Moonraker REST + WebSocket JSON-RPC API for our
MoonrakerAdapter unit tests. NOT a complete Moonraker simulation.

Endpoints simulated:
    GET  /printer/info                  -> {"state": "ready", "software_version": "0.9.x"}
    GET  /printer/objects/list          -> {"objects": ["heater_bed", "extruder", "print_stats", "display_status"]}
    WS   /websocket                     -> JSON-RPC; supports:
        printer.objects.subscribe        -> immediate snapshot
        notify_status_update              -> server-pushed updates (test triggers via push_status())
    POST /server/files/upload           -> 201 {"item": {"path": <name>, "root": "gcodes"}, "print_started": False}
    POST /printer/print/start           -> 200 {"result": "ok"}
    POST /printer/print/pause           -> 200 {"result": "ok"}
    POST /printer/print/resume          -> 200 {"result": "ok"}
    POST /printer/print/cancel          -> 200 {"result": "ok"}

Usage in tests:
    server = FakeMoonraker()
    async with server.serving() as port:
        adapter = MoonrakerAdapter(printer_id="x", name="y", host="127.0.0.1", port=port)
        ...
"""
from __future__ import annotations

import asyncio
import contextlib
import json
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

from aiohttp import web, WSMsgType


@dataclass
class FakeMoonraker:
    """In-memory Moonraker stub. Tests can mutate `state` to simulate printer changes."""

    state: dict[str, Any] = field(
        default_factory=lambda: {
            "extruder": {"temperature": 25.0, "target": 0.0},
            "heater_bed": {"temperature": 24.5, "target": 0.0},
            "print_stats": {"state": "standby", "filename": "", "total_duration": 0, "print_duration": 0},
            "display_status": {"progress": 0.0, "message": ""},
        }
    )

    # Records every write action: list of dicts {"action": str, ...extra}
    actions: list[dict[str, Any]] = field(default_factory=list)

    # Set to True to make the NEXT write endpoint return HTTP 500
    force_failure: bool = False

    _subscribed_clients: list[Any] = field(default_factory=list)

    async def _handle_info(self, request: web.Request) -> web.Response:
        return web.json_response(
            {
                "result": {
                    "state": "ready",
                    "software_version": "v0.9.3-mock",
                    "hostname": "fake-printer",
                }
            }
        )

    async def _handle_objects_list(self, request: web.Request) -> web.Response:
        return web.json_response(
            {"result": {"objects": list(self.state.keys())}}
        )

    async def _handle_websocket(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self._subscribed_clients.append(ws)

        async for msg in ws:
            if msg.type == WSMsgType.TEXT:
                req = json.loads(msg.data)
                method = req.get("method")
                req_id = req.get("id")
                if method == "printer.objects.subscribe":
                    # Reply with current snapshot
                    await ws.send_json(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "result": {
                                "eventtime": 0,
                                "status": dict(self.state),
                            },
                        }
                    )
                elif method == "printer.info":
                    await ws.send_json(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "result": {"state": "ready"},
                        }
                    )
                else:
                    await ws.send_json(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "error": {"code": -32601, "message": "method not found"},
                        }
                    )
            elif msg.type == WSMsgType.ERROR:
                break

        if ws in self._subscribed_clients:
            self._subscribed_clients.remove(ws)
        return ws

    async def push_status(self, update: dict[str, Any]) -> None:
        """Test helper: simulate a server-pushed status update to all WS clients."""
        msg = {
            "jsonrpc": "2.0",
            "method": "notify_status_update",
            "params": [update, 0],  # [status, eventtime]
        }
        for ws in list(self._subscribed_clients):
            if not ws.closed:
                await ws.send_json(msg)

    # -------------------------------------------------------------------------
    # Write endpoint handlers (Phase 3-C)
    # -------------------------------------------------------------------------

    def _maybe_force_fail(self) -> web.Response | None:
        """If force_failure is set, clear it and return a 500 response."""
        if self.force_failure:
            self.force_failure = False
            return web.Response(status=500, text="forced failure")
        return None

    async def _handle_upload(self, request: web.Request) -> web.Response:
        fail = self._maybe_force_fail()
        if fail is not None:
            return fail

        reader = await request.multipart()
        filename = "unknown"
        async for part in reader:
            if part.name == "file":
                filename = part.filename or "unknown"
                # Read and discard the body — we only care about the filename
                await part.read()

        self.actions.append({"action": "upload", "filename": filename})
        return web.json_response(
            {"item": {"path": filename, "root": "gcodes"}, "print_started": False},
            status=201,
        )

    async def _handle_print_start(self, request: web.Request) -> web.Response:
        fail = self._maybe_force_fail()
        if fail is not None:
            return fail

        # Moonraker accepts filename as query param OR as POST form body
        filename = request.rel_url.query.get("filename", "")
        if not filename:
            try:
                data = await request.post()
                filename = data.get("filename", "")
            except Exception:
                filename = ""
        self.actions.append({"action": "start", "filename": filename})
        return web.json_response({"result": "ok"})

    async def _handle_print_pause(self, request: web.Request) -> web.Response:
        fail = self._maybe_force_fail()
        if fail is not None:
            return fail
        self.actions.append({"action": "pause"})
        return web.json_response({"result": "ok"})

    async def _handle_print_resume(self, request: web.Request) -> web.Response:
        fail = self._maybe_force_fail()
        if fail is not None:
            return fail
        self.actions.append({"action": "resume"})
        return web.json_response({"result": "ok"})

    async def _handle_print_cancel(self, request: web.Request) -> web.Response:
        fail = self._maybe_force_fail()
        if fail is not None:
            return fail
        self.actions.append({"action": "cancel"})
        return web.json_response({"result": "ok"})

    @contextlib.asynccontextmanager
    async def serving(self) -> AsyncIterator[int]:
        """Start the mock server on a random local port; yields the port number."""
        app = web.Application()
        # Read endpoints
        app.router.add_get("/printer/info", self._handle_info)
        app.router.add_get("/printer/objects/list", self._handle_objects_list)
        app.router.add_get("/websocket", self._handle_websocket)
        # Write endpoints (Phase 3-C)
        app.router.add_post("/server/files/upload", self._handle_upload)
        app.router.add_post("/printer/print/start", self._handle_print_start)
        app.router.add_post("/printer/print/pause", self._handle_print_pause)
        app.router.add_post("/printer/print/resume", self._handle_print_resume)
        app.router.add_post("/printer/print/cancel", self._handle_print_cancel)

        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, host="127.0.0.1", port=0)
        await site.start()

        # Discover the actual port aiohttp picked
        port = site._server.sockets[0].getsockname()[1]
        try:
            yield port
        finally:
            await runner.cleanup()
