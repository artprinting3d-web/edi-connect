"""Async orchestrator for PrintERP Bridge daemon.

Lifecycle:
  1. Start aiohttp web server on http://127.0.0.1:7770 (always up).
  2. If already paired, connect MQTT + start heartbeat task immediately.
  3. If not paired, wait for user to enter pairing code via web UI.
  4. On graceful shutdown: cancel heartbeat, disconnect MQTT, cleanup web runner.
"""
from __future__ import annotations

import asyncio
import json
import logging
import platform
import signal
import ssl
import sys
from pathlib import Path


def _find_cert_dir() -> "Path | None":
    """Locate the bridge HTTPS cert: the user's config dir first, then the copy
    bundled INTO the packaged binary (PyInstaller extracts data to sys._MEIPASS).
    Bundling ships one cert for bridge.edufacturing.com (→127.0.0.1) with EDi
    Connect so a fresh user's agent serves https on 7771 with zero setup —
    Plex-style; the key only ever protects the user's own loopback."""
    meipass = getattr(sys, "_MEIPASS", "")
    candidates = [Path.home() / ".printerp-bridge" / "certs"]
    if meipass:
        candidates.append(Path(meipass) / "certs")
    for d in candidates:
        if (d / "bridge-fullchain.pem").exists() and (d / "bridge-privkey.pem").exists():
            return d
    return None

from aiohttp import web

from printerp_bridge import config as cfg
from printerp_bridge import pairing as pairing_mod
from printerp_bridge import printers as printers_mod
from printerp_bridge import web as web_mod
import requests

from printerp_bridge.adapters import ADAPTERS
from printerp_bridge.adapters.base import PrinterAdapter
from printerp_bridge.command_consumer import CommandConsumer
from printerp_bridge.heartbeat import BRIDGE_VERSION, Heartbeat
from printerp_bridge.mqtt_client import BridgeMQTT
from printerp_bridge.telemetry import TelemetryBatcher

log = logging.getLogger(__name__)

# Module-level state — single-process daemon, simple is fine.
_state: dict = {
    "mqtt": None,
    "heartbeat_task": None,
    "last_mqtt_error": None,
    # printer_id -> {"adapter": MoonrakerAdapter, "stream_task": Task, "batcher_task": Task, "batcher": TelemetryBatcher}
    "printers": {},
}


def _os_type() -> str:
    s = platform.system()
    return {"Windows": "windows", "Linux": "linux", "Darwin": "macos"}.get(s, "linux")


def _live_status() -> dict:
    """Status provider injected via DI into web app — exposes live MQTT state.

    Note: mqtt.is_connected is a single bool read; CPython GIL guarantees atomicity.
    """
    pairing = cfg.get_pairing()
    mqtt = _state.get("mqtt")
    return {
        "paired": pairing is not None,
        "bridge_id": pairing["bridge_id"] if pairing else None,
        "owner_user_id": pairing["owner_user_id"] if pairing else None,
        "mqtt_connected": bool(mqtt and mqtt.is_connected),
        "last_mqtt_error": _state.get("last_mqtt_error"),
    }


def _log_task_exception(task: asyncio.Task) -> None:
    if task.cancelled():
        return
    exc = task.exception()
    if exc:
        log.exception("MQTT/heartbeat task failed", exc_info=exc)
        _state["last_mqtt_error"] = str(exc)


def _build_adapter(p: dict) -> PrinterAdapter:
    cls = ADAPTERS.get(p["adapter"])
    if cls is None:
        raise ValueError(f"unknown adapter: {p['adapter']}")
    kwargs = {
        "printer_id": p["id"],
        "name": p["name"],
        "host": p["host"],
        "port": p["port"],
        "api_key": p.get("api_key", ""),
    }
    if p.get("serial_number"):
        kwargs["serial_number"] = p["serial_number"]
    return cls(**kwargs)


async def _start_printer(printer_id: str) -> None:
    """Spawn adapter + batcher + stream-relay tasks for one printer."""
    p = printers_mod.get_printer(printer_id)
    if not p:
        log.warning("_start_printer called for unknown id=%s", printer_id)
        return
    if not p.get("enabled", True):
        log.info("printer %s disabled, skipping", printer_id)
        return
    if printer_id in _state["printers"]:
        log.info("printer %s already running, skipping", printer_id)
        return
    pairing = cfg.get_pairing()
    if not pairing:
        log.warning("not paired; can't start printer %s yet", printer_id)
        return
    mqtt = _state.get("mqtt")
    if not mqtt:
        log.warning("MQTT not connected; can't start printer %s yet", printer_id)
        return

    adapter = _build_adapter(p)
    try:
        await adapter.connect()
    except Exception as exc:
        log.warning("printer %s connect failed: %s; retry in 30s", printer_id, exc)
        await asyncio.sleep(30)
        asyncio.create_task(_start_printer(printer_id))
        return

    topic = f"{pairing['topic_prefix']}/telemetry/{printer_id}"
    batcher = TelemetryBatcher(mqtt=mqtt, topic=topic, window_s=5.0)
    batcher_task = asyncio.create_task(batcher.run())

    # Publish a RETAINED identity record so the cloud can auto-register this
    # printer (name/serial) without any manual data entry — this is what makes
    # a freshly-discovered printer appear by name in the app on its own. Retained
    # => a consumer that (re)connects later still receives the last identity.
    meta_topic = f"{pairing['topic_prefix']}/printers/{printer_id}"
    meta = {
        "id": printer_id,
        "name": p.get("name", ""),
        "adapter": p.get("adapter", ""),
        "serial": p.get("serial_number", ""),
    }
    try:
        mqtt.publish(meta_topic, json.dumps(meta), qos=1, retain=True)
        log.info("printer %s identity published (topic=%s)", printer_id, meta_topic)
    except Exception:
        log.exception("printer %s identity publish failed (non-fatal)", printer_id)

    async def _relay() -> None:
        try:
            async for point in adapter.stream_telemetry():
                batcher.enqueue(point)
        except asyncio.CancelledError:
            raise
        except ConnectionError as exc:
            log.warning("printer %s lost connection: %s; will retry in 5s", printer_id, exc)
            await asyncio.sleep(5)
            # Re-enter via _start_printer for retry — remove ourselves from _state first
            _state["printers"].pop(printer_id, None)
            try:
                await adapter.disconnect()
            except Exception:
                pass
            asyncio.create_task(_start_printer(printer_id))
        except Exception:
            log.exception("printer %s stream crashed", printer_id)

    stream_task = asyncio.create_task(_relay())

    _state["printers"][printer_id] = {
        "adapter": adapter,
        "batcher": batcher,
        "batcher_task": batcher_task,
        "stream_task": stream_task,
    }
    log.info("printer %s started (topic=%s)", printer_id, topic)


async def _stop_printer(printer_id: str) -> None:
    """Cancel tasks + disconnect adapter for one printer."""
    entry = _state["printers"].pop(printer_id, None)
    if not entry:
        return
    for task_key in ("stream_task", "batcher_task"):
        t = entry.get(task_key)
        if t and not t.done():
            t.cancel()
            try:
                await t
            except asyncio.CancelledError:
                pass
    adapter = entry.get("adapter")
    if adapter:
        try:
            await adapter.disconnect()
        except Exception:
            log.exception("printer %s disconnect failed", printer_id)
    log.info("printer %s stopped", printer_id)


def _handle_auth_revoked() -> None:
    log.error("Bridge appears revoked from PrintERP; resetting config — user must re-pair")
    cfg.reset()
    _state["last_mqtt_error"] = "bridge revoked from cloud; please re-pair"


async def _connect_mqtt_and_start_heartbeat() -> None:
    """Reads pairing from config, opens MQTT connection, launches heartbeat task."""
    pairing = cfg.get_pairing()
    if not pairing:
        log.error("_connect_mqtt_and_start_heartbeat called but not paired")
        return

    loop = asyncio.get_running_loop()

    def _on_mqtt_connected() -> None:
        # Fires from paho's network thread — schedule async work back on the event loop
        log.info("MQTT connected; spawning printer tasks")
        for p in printers_mod.list_printers():
            if not p.get("enabled", True):
                continue
            loop.call_soon_threadsafe(
                lambda pid=p["id"]: asyncio.create_task(_start_printer(pid))
            )

    client_id = f"printerp-bridge-{pairing['bridge_id']}"
    mqtt = BridgeMQTT(
        host=pairing["broker_host"],
        port=pairing["broker_port"],
        username=pairing["mqtt_username"],
        password=pairing["mqtt_password"],
        client_id=client_id,
        on_connect=_on_mqtt_connected,
        on_auth_failed=_handle_auth_revoked,
    )
    mqtt.connect()
    _state["mqtt"] = mqtt

    # --- Command consumer (Phase 3-C) ----------------------------------------
    def _adapter_lookup(pid: str):
        ctx = _state["printers"].get(pid)
        # _state["printers"][pid] = {"adapter": ..., "batcher": ..., "batcher_task": ..., "stream_task": ...}
        return ctx["adapter"] if ctx else None

    def _http_download(url: str, dest: str) -> str:
        with requests.get(url, stream=True, timeout=60) as r:
            r.raise_for_status()
            with open(dest, "wb") as fh:
                for chunk in r.iter_content(chunk_size=1 << 20):
                    fh.write(chunk)
        return dest

    consumer = CommandConsumer(
        topic_prefix=pairing["topic_prefix"],
        adapter_lookup=_adapter_lookup,
        publish=lambda t, p: mqtt.publish(t, p, qos=1),
        download=_http_download,
    )
    _state["cmd_consumer"] = consumer

    def _on_cmd_message(topic: str, payload: bytes) -> None:
        loop.call_soon_threadsafe(
            lambda: asyncio.create_task(consumer.handle(topic, payload))
        )

    mqtt.subscribe(f"{pairing['topic_prefix']}/cmd/+", _on_cmd_message, qos=1)
    # -------------------------------------------------------------------------

    hb = Heartbeat(mqtt, topic=f"{pairing['topic_prefix']}/health", interval_s=30.0)
    _state["heartbeat_task"] = asyncio.create_task(hb.run())
    log.info(
        "MQTT + heartbeat queued; printers will spawn on connect (bridge_id=%s owner_user_id=%s)",
        pairing["bridge_id"], pairing["owner_user_id"],
    )


async def _on_pair_submit(code: str) -> dict:
    """Called by web UI POST /pair. Claims via WP cloud, stores config, kicks MQTT."""
    machine_id = cfg.get_machine_id()
    loop = asyncio.get_running_loop()
    try:
        # pairing.claim is sync (requests) — offload from event loop
        claim = await loop.run_in_executor(
            None,
            lambda: pairing_mod.claim(code, machine_id, _os_type(), BRIDGE_VERSION),
        )
    except pairing_mod.CodeInvalid:
        raise ValueError("Pairing code not recognized.")
    except pairing_mod.CodeConsumed:
        raise ValueError("Pairing code already used.")
    except pairing_mod.CodeExpired:
        raise ValueError("Pairing code expired. Generate a new one in PrintERP.")
    except pairing_mod.RateLimited:
        raise ValueError("Too many attempts. Try again in 1 minute.")
    except pairing_mod.PairingError as exc:
        raise ValueError(f"Pairing failed: {exc}")

    cfg.set_pairing(claim)
    log.info("paired as bridge_id=%s owner_user_id=%s",
             claim["bridge_id"], claim["owner_user_id"])

    # Kick MQTT in background — don't block the web response
    task = asyncio.create_task(_connect_mqtt_and_start_heartbeat())
    task.add_done_callback(_log_task_exception)

    return {
        "bridge_id": claim["bridge_id"],
        "owner_user_id": claim["owner_user_id"],
    }


def shutdown_sync() -> None:
    """Best-effort sync cleanup — called from __main__ when async loop exits abnormally."""
    mqtt = _state.get("mqtt")
    if mqtt:
        try:
            mqtt.disconnect()
        except Exception:
            log.exception("mqtt.disconnect failed during sync shutdown")


async def run_bridge() -> None:
    """Top-level orchestrator. Blocks until SIGINT/SIGTERM."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    log.info("PrintERP Bridge v%s starting (os=%s)", BRIDGE_VERSION, _os_type())

    # If paired, connect MQTT right away (don't make user re-open browser)
    if cfg.is_paired():
        log.info("paired config found; connecting MQTT")
        task = asyncio.create_task(_connect_mqtt_and_start_heartbeat())
        task.add_done_callback(_log_task_exception)
    else:
        log.info("not paired; waiting for code at http://127.0.0.1:7770")

    # Start web server (non-blocking via AppRunner)
    # Pass _live_status via DI — no module-level monkeypatching
    app = await web_mod.create_app(
        _on_pair_submit,
        status_provider=_live_status,
        on_printer_added=_start_printer,
        on_printer_removed=_stop_printer,
        # Local device API (SD browse, camera relay) reaches the live adapter.
        adapter_lookup=lambda pid: (_state["printers"].get(pid) or {}).get("adapter"),
    )
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host="127.0.0.1", port=7770)

    # Finding #11: friendly error on port conflict
    try:
        await site.start()
    except OSError as exc:
        if exc.errno in (10048, 98):  # WSAEADDRINUSE / EADDRINUSE
            log.error("port 7770 is in use — is another printerp-bridge already running?")
            return
        raise
    log.info("config UI listening on http://127.0.0.1:7770")

    # Optional HTTPS site (Plex-style) — lets the HOSTED https slicer reach the
    # bridge for camera/SD without mixed-content. Cert is for
    # bridge.edufacturing.com (public A-record → 127.0.0.1); the browser trusts
    # it (real Let's Encrypt) and connects to the LOCAL bridge. Skipped cleanly
    # if the cert isn't present, so the daemon still runs without it.
    cert_dir = _find_cert_dir()
    if cert_dir is not None:
        cert_f, key_f = cert_dir / "bridge-fullchain.pem", cert_dir / "bridge-privkey.pem"
        try:
            ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ssl_ctx.load_cert_chain(str(cert_f), str(key_f))
            https_site = web.TCPSite(runner, host="127.0.0.1", port=7771, ssl_context=ssl_ctx)
            await https_site.start()
            log.info("HTTPS device API on https://bridge.edufacturing.com:7771 (cert loaded)")
        except Exception:  # noqa: BLE001
            log.exception("failed to start HTTPS site on 7771 (hosted camera/SD disabled)")
    else:
        log.info("no bridge cert at %s — HTTPS (hosted camera/SD) disabled", cert_dir)

    # Wait for shutdown signal
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()

    def _shutdown_handler() -> None:
        log.info("shutdown signal received")
        stop.set()

    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is None:
            continue
        try:
            loop.add_signal_handler(sig, _shutdown_handler)
        except (NotImplementedError, RuntimeError):
            # Windows: add_signal_handler raises NotImplementedError before 3.8
            # or for SIGTERM. Fall back to KeyboardInterrupt for SIGINT.
            log.debug("could not register handler for %s", sig_name)

    try:
        await stop.wait()
    except (KeyboardInterrupt, asyncio.CancelledError):
        log.info("interrupted")

    # Graceful shutdown
    log.info("shutting down")
    for pid in list(_state["printers"].keys()):
        await _stop_printer(pid)
    hb_task = _state.get("heartbeat_task")
    if hb_task and not hb_task.done():
        hb_task.cancel()
        try:
            await hb_task
        except asyncio.CancelledError:
            pass
    mqtt = _state.get("mqtt")
    if mqtt:
        mqtt.disconnect()
    await runner.cleanup()
    log.info("bye")
