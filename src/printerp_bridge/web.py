"""aiohttp config UI for the Bridge daemon (http://127.0.0.1:7770)."""
from __future__ import annotations

import asyncio
import json
import logging
import re
from pathlib import Path
from typing import Awaitable, Callable, Optional

from aiohttp import web

from printerp_bridge import camera as camera_mod
from printerp_bridge import config as cfg
from printerp_bridge import printers as printers_mod
from printerp_bridge.discovery import discover_all

log = logging.getLogger(__name__)

CODE_RE = re.compile(r"^\d{6}$")
TEMPLATE_DIR = Path(__file__).parent / "templates"

# Cache templates at module load — avoids disk reads on every request
_PAIR_HTML = (TEMPLATE_DIR / "pair.html").read_text(encoding="utf-8")
_PRINTERS_HTML = (TEMPLATE_DIR / "printers.html").read_text(encoding="utf-8")


# --- CSRF / origin guard middleware -------------------------------------------

# Origins allowed to POST to the bridge (e.g. the zero-typing /pair handoff): the
# bridge's own loopback UI + the EDi slicer (hosted + dev). A page from any OTHER
# origin can't pair the user's bridge — and the pairing code itself is a secret the
# authenticated slicer session minted, so even a leaked endpoint is inert without it.
_SLICER_ORIGINS = (
    "http://127.0.0.1:7770", "http://localhost:7770",
    "https://bridge.edufacturing.com:7771",
    "https://slicer.edufacturing.com",
    "http://localhost:5177", "http://localhost:5188", "http://localhost:5189",
)


def _echo_origin(request: web.Request) -> str:
    """The request's Origin if it is allow-listed, else "" — and "" means the
    caller must OMIT Access-Control-Allow-Origin entirely, so the browser refuses
    to hand the response body to the calling page.

    This used to fall back to "*". That was defensible while the bridge only
    listened on 127.0.0.1: the loopback Host header was the trust boundary,
    because only software already on the machine could reach it. Adding the
    Plex-style https site (bridge.edufacturing.com → 127.0.0.1, port 7771)
    broke that assumption — the browser is "software on this machine", so ANY
    page the user visits can now reach these routes. With "*" such a page could
    read the SD listing and pull the live camera into a canvas.
    """
    o = request.headers.get("Origin", "")
    return o if o in _SLICER_ORIGINS else ""


@web.middleware
async def _origin_guard(request: web.Request, handler):
    # Host header: loopback OR the Plex-style bridge domain (a public A-record that
    # resolves to 127.0.0.1, so it's still local). Defends against DNS rebinding.
    host = request.headers.get("Host", "")
    host_lower = host.lower().split(":")[0]
    if host_lower not in ("127.0.0.1", "localhost", "::1", "[::1]", "bridge.edufacturing.com"):
        log.warning("rejected request with non-loopback Host=%s", host)
        return web.json_response(
            {"error": "non-loopback Host header"}, status=403
        )

    # CORS + Private-Network-Access preflight. The HOSTED slicer is a "public"
    # origin reaching this "private/local" bridge; Chrome sends an OPTIONS
    # preflight with Access-Control-Request-Private-Network — answer it or
    # camera/SD/pair are blocked.
    if request.method == "OPTIONS":
        headers = {
            "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
            "Access-Control-Allow-Headers": "content-type",
            "Access-Control-Allow-Private-Network": "true",
            "Cross-Origin-Resource-Policy": "cross-origin",
            "Vary": "Origin",
        }
        allowed = _echo_origin(request)
        if allowed:
            headers["Access-Control-Allow-Origin"] = allowed
        return web.Response(status=204, headers=headers)

    if request.method in ("POST", "DELETE", "PUT", "PATCH"):
        origin = request.headers.get("Origin")
        if origin and origin not in _SLICER_ORIGINS:
            log.warning("rejected cross-origin %s from Origin=%s", request.method, origin)
            return web.json_response(
                {"error": "cross-origin requests not allowed"}, status=403
            )
    return await handler(request)


@web.middleware
async def _csp_header(request: web.Request, handler):
    resp = await handler(request)
    resp.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'"
    )
    resp.headers["X-Frame-Options"] = "DENY"
    return resp


# Module-level hook — only used by _handle_root to check paired state.
def _is_paired() -> bool:
    return cfg.is_paired()


def _default_status() -> dict:
    """Default status provider — reads only from config (no live MQTT state)."""
    pairing = cfg.get_pairing()
    return {
        "paired": pairing is not None,
        "bridge_id": pairing["bridge_id"] if pairing else None,
        "owner_user_id": pairing["owner_user_id"] if pairing else None,
        # main.py injects a live status_provider via DI to expose real MQTT state
        "mqtt_connected": False,
    }


async def _handle_root(request: web.Request) -> web.Response:
    if _is_paired():
        return web.Response(text=_PRINTERS_HTML, content_type="text/html")
    return web.Response(text=_PAIR_HTML, content_type="text/html")


async def _handle_pair(request: web.Request) -> web.Response:
    # CORS-open (see _origin_guard) so the slicer can hand the pairing code over
    # localhost — zero typing. The code is a secret the authenticated slicer minted.
    on_pair = request.app["on_pair"]
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return _cors(web.json_response({"error": "invalid JSON"}, status=400), request)

    code = str(body.get("code", "")).strip()
    if not CODE_RE.match(code):
        return _cors(web.json_response({"error": "code must be exactly 6 digits"}, status=400), request)

    try:
        result = await on_pair(code)
    except Exception as exc:
        log.warning("pair attempt failed: %s", exc)
        return _cors(web.json_response({"error": str(exc)}, status=400), request)

    return _cors(web.json_response(result, status=200), request)


async def _handle_status(request: web.Request) -> web.Response:
    # CORS-open so the slicer (a different origin) can poll to auto-detect the
    # bridge for zero-typing pairing.
    return _cors(web.json_response(request.app["status_provider"]()), request)


async def _handle_reset(request: web.Request) -> web.Response:
    cfg.reset()
    return web.json_response({"ok": True, "msg": "config wiped — restart daemon to re-pair"})


async def _handle_list_printers(request: web.Request) -> web.Response:
    return web.json_response(printers_mod.list_printers())


async def _handle_add_printer(request: web.Request) -> web.Response:
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"error": "invalid JSON"}, status=400)

    required = ("name", "adapter", "host", "port")
    missing = [f for f in required if f not in body]
    if missing:
        return web.json_response(
            {"error": f"missing fields: {', '.join(missing)}"}, status=400
        )

    try:
        pid = printers_mod.add_printer(
            name=str(body["name"]),
            adapter=str(body["adapter"]),
            host=str(body["host"]),
            port=int(body["port"]),
            api_key=str(body.get("api_key", "")),
            serial_number=str(body.get("serial_number", "")),
        )
    except ValueError as exc:
        return web.json_response({"error": str(exc)}, status=400)

    hook = request.app.get("on_printer_added")
    if hook:
        try:
            await hook(pid)
        except Exception:
            log.exception("on_printer_added hook failed for %s", pid)

    printer = printers_mod.get_printer(pid)
    return web.json_response(printer, status=201)


async def _handle_discover(request: web.Request) -> web.Response:
    """Trigger a network scan (mDNS + Bambu LAN port-scan); returns
    DiscoveredPrinter dicts as a JSON array. Bambu hits carry a
    `properties.needs_access_code` flag so the UI asks for the 8-digit code."""
    try:
        timeout_s = float(request.query.get("timeout", "5.0"))
    except ValueError:
        timeout_s = 5.0
    # Clamp to a sane range
    timeout_s = max(0.5, min(15.0, timeout_s))

    found = await discover_all(timeout_s=timeout_s)
    return web.json_response([p.to_dict() for p in found])


async def _handle_add_from_discovery(request: web.Request) -> web.Response:
    """Convenience: identical to POST /printers but semantically marks the source
    as a discovery hit (no api_key required, no validation differences).

    Today it's a thin alias of _handle_add_printer — kept separate so future
    versions can attach provenance metadata (e.g. service_name) for de-duping.
    """
    # TODO(phase-1c-C): attach provenance metadata (service_name, mDNS TXT records)
    # to printer record for de-dup + display in UI.
    return await _handle_add_printer(request)


async def _handle_remove_printer(request: web.Request) -> web.Response:
    pid = request.match_info["id"]
    hook = request.app.get("on_printer_removed")
    if hook:
        try:
            await hook(pid)
        except Exception:
            log.exception("on_printer_removed hook failed for %s", pid)
    printers_mod.remove_printer(pid)
    return web.json_response({"removed": pid})


# --- Local device API (SD browse + camera) --------------------------------
# These serve the browser directly from the loopback bridge (not via PrintERP),
# because their payloads (a file list, a live MJPEG stream) don't fit the
# fire-and-forget MQTT cmd/ack channel. CORS is opened only for the allow-listed
# slicer origins (see _echo_origin) — the loopback Host header stopped being a
# sufficient boundary once the bridge became reachable from the browser via
# bridge.edufacturing.com:7771.

def _cors(resp: web.StreamResponse, request: Optional[web.Request] = None) -> web.StreamResponse:
    origin = _echo_origin(request) if request is not None else ""
    if origin:
        resp.headers["Access-Control-Allow-Origin"] = origin
    resp.headers["Vary"] = "Origin"
    # The slicer app runs under COEP:require-corp (SharedArrayBuffer / wasm
    # threads), which blocks cross-origin subresources unless they opt in with
    # a CORP header — the camera <img> needs this or it's ERR_BLOCKED_BY_RESPONSE.
    # CORP permits EMBEDDING only; without the ACAO above a foreign page still
    # cannot read the bytes (tainted canvas), which is what actually matters.
    resp.headers["Cross-Origin-Resource-Policy"] = "cross-origin"
    resp.headers["Access-Control-Allow-Private-Network"] = "true"
    return resp


async def _handle_sdcard(request: web.Request) -> web.Response:
    lookup = request.app.get("adapter_lookup")
    adapter = lookup(request.match_info["id"]) if lookup else None
    if adapter is None:
        return _cors(web.json_response({"error": "unknown/not-running printer"}, status=404), request)
    path = request.query.get("path", "/sdcard/cache")
    res = await adapter.list_sdcard(path)
    body = {"ok": res.ok, "detail": res.detail, **(res.printer_response or {})}
    return _cors(web.json_response(body), request)


async def _handle_camera(request: web.Request) -> web.StreamResponse:
    """MJPEG (multipart/x-mixed-replace) relay of the printer's port-6000 live
    stream — an <img src> in the web app consumes it directly. Frames are pulled
    on a worker thread (blocking socket) and written to the response as they
    arrive; the response ends when the client disconnects or the stream stops."""
    lookup = request.app.get("adapter_lookup")
    adapter = lookup(request.match_info["id"]) if lookup else None
    if adapter is None or not getattr(adapter, "host", None):
        return _cors(web.json_response({"error": "unknown/not-running printer"}, status=404), request)

    headers = {
        "Content-Type": "multipart/x-mixed-replace; boundary=frame",
        "Cross-Origin-Resource-Policy": "cross-origin",
        "Access-Control-Allow-Private-Network": "true",
        "Cache-Control": "no-cache, no-store",
        "Vary": "Origin",
    }
    # Only the allow-listed slicer origins may READ the frames; a foreign page
    # gets no ACAO, so canvas reads of the workshop camera stay tainted.
    allowed = _echo_origin(request)
    if allowed:
        headers["Access-Control-Allow-Origin"] = allowed
    resp = web.StreamResponse(status=200, headers=headers)
    await resp.prepare(request)

    loop = asyncio.get_event_loop()
    gen = camera_mod.jpeg_frames(adapter.host, adapter.access_code)
    try:
        while True:
            frame = await loop.run_in_executor(None, lambda: next(gen, None))
            if frame is None:
                break
            # No per-part Content-Length — Chrome's <img> MJPEG parser is more
            # reliable delimiting purely by the boundary. Leading CRLF before each
            # boundary per the multipart spec (harmless preamble before the first).
            await resp.write(
                b"\r\n--frame\r\nContent-Type: image/jpeg\r\n\r\n" + frame
            )
    except (ConnectionResetError, asyncio.CancelledError):
        pass  # client went away
    except Exception:  # noqa: BLE001
        log.exception("camera relay error for printer %s", request.match_info["id"])
    finally:
        await loop.run_in_executor(None, gen.close)
    return resp


async def create_app(
    on_pair_submit: Callable[[str], Awaitable[dict]],
    status_provider: Optional[Callable[[], dict]] = None,
    on_printer_added: Optional[Callable[[str], Awaitable[None]]] = None,
    on_printer_removed: Optional[Callable[[str], Awaitable[None]]] = None,
    adapter_lookup: Optional[Callable[[str], object]] = None,
) -> web.Application:
    app = web.Application(middlewares=[_origin_guard, _csp_header])
    app["on_pair"] = on_pair_submit
    app["status_provider"] = status_provider or _default_status
    app["on_printer_added"] = on_printer_added
    app["on_printer_removed"] = on_printer_removed
    app["adapter_lookup"] = adapter_lookup
    app.router.add_get("/api/printers/{id}/sdcard", _handle_sdcard)
    app.router.add_get("/api/printers/{id}/camera.mjpeg", _handle_camera)
    app.router.add_get("/", _handle_root)
    app.router.add_post("/pair", _handle_pair)
    app.router.add_get("/status", _handle_status)
    app.router.add_post("/reset", _handle_reset)
    app.router.add_get("/printers", _handle_list_printers)
    app.router.add_post("/printers", _handle_add_printer)
    app.router.add_delete("/printers/{id}", _handle_remove_printer)
    app.router.add_get("/discover", _handle_discover)
    app.router.add_post("/printers/from_discovery", _handle_add_from_discovery)
    return app


def run_server(app: web.Application, host: str = "127.0.0.1", port: int = 7770) -> None:
    """Blocking dev runner."""
    web.run_app(app, host=host, port=port)
