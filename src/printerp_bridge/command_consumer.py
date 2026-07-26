"""Bridge-side command consumer: cmd topic -> adapter write call -> cmd_ack.

Wired into main.py on MQTT connect. paho delivers messages on its network
thread; main.py bounces handle() onto the asyncio loop.
"""
from __future__ import annotations

import json
import logging
import re
import tempfile
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlsplit

from printerp_bridge.adapters.base import ControlResult, PrinterAdapter

log = logging.getLogger(__name__)

_TOPIC_RE = re.compile(r"/cmd/(\d+)$")
_SIMPLE_CMDS = {"pause", "resume", "cancel", "home"}


def _suffix_of(name: str | None) -> str:
    """Dotted suffix chain of a filename, e.g. 'a.gcode.3mf' -> '.gcode.3mf'.
    Empty string if name is falsy or has no dot."""
    if not name:
        return ""
    return "".join(Path(name).suffixes)


def _tmp_suffix(filename: str | None, gcode_url: str) -> str:
    """Extension-agnostic tmp-file suffix for a start_job download.

    Priority: the payload's own `filename` (Task 5 scheduler contract) ->
    the gcode_url's path basename -> ".gcode" as a last-resort default
    (keeps the old 2-key legacy payload working byte-for-byte).

    Bambu's project_file command needs the real archive extension
    (.gcode.3mf / .3mf) on disk — a hardcoded ".gcode" would silently
    truncate/mislabel a 3MF package.
    """
    suf = _suffix_of(filename)
    if suf:
        return suf
    url_name = Path(urlsplit(gcode_url).path).name
    suf = _suffix_of(url_name)
    if suf:
        return suf
    return ".gcode"


class CommandConsumer:
    def __init__(
        self,
        topic_prefix: str,
        adapter_lookup: Callable[[str], Optional[PrinterAdapter]],
        publish: Callable[[str, bytes], None],
        download: Callable[[str, str], str],
        seen_cap: int = 512,
    ) -> None:
        self._prefix = topic_prefix.rstrip("/")
        self._lookup = adapter_lookup
        self._publish = publish
        self._download = download
        self._seen: dict[str, dict] = {}
        self._seen_order: list[str] = []
        self._seen_cap = seen_cap

    def _emit(self, printer_id: str, body: dict) -> None:
        topic = f"{self._prefix}/cmd_ack/{printer_id}"
        self._publish(topic, json.dumps(body).encode())

    def _remember(self, uuid: str, body: dict) -> None:
        self._seen[uuid] = body
        self._seen_order.append(uuid)
        if len(self._seen_order) > self._seen_cap:
            old = self._seen_order.pop(0)
            self._seen.pop(old, None)

    async def handle(self, topic: str, payload: bytes) -> None:
        m = _TOPIC_RE.search(topic)
        if not m:
            log.warning("cmd topic not parseable: %s", topic)
            return
        printer_id = m.group(1)

        try:
            data = json.loads(payload)
        except Exception:
            log.warning("cmd payload not JSON on %s", topic)
            return

        uuid = str(data.get("uuid", ""))
        cmd = str(data.get("cmd", ""))
        if not uuid or not cmd:
            log.warning("cmd missing uuid/cmd: %s", data)
            return

        # Idempotent re-ack on duplicate (MQTT QoS-1 is at-least-once).
        if uuid in self._seen:
            self._emit(printer_id, self._seen[uuid])
            return

        adapter = self._lookup(printer_id)
        if adapter is None:
            body = {"cmd_uuid": uuid, "status": "failed",
                    "reason": f"unknown/not-running printer {printer_id}"}
            self._remember(uuid, body)
            self._emit(printer_id, body)
            return

        try:
            if cmd == "start_job":
                gcode_url = data.get("gcode_url")
                job_id = int(data.get("job_id", 0))
                if not gcode_url:
                    raise ValueError("start_job missing gcode_url")
                filename = data.get("filename") or None
                ams_slot = int(data.get("ams_slot", -1))
                suffix = _tmp_suffix(filename, gcode_url)
                tmp = str(Path(tempfile.gettempdir()) / f"printerp-{uuid}{suffix}")
                local = self._download(gcode_url, tmp)
                remote_name = filename or Path(local).name
                up = await adapter.upload_gcode(local, remote_name)
                if not up.ok:
                    raise RuntimeError(f"upload failed: {up.detail}")
                res = await adapter.start_job(remote_name, job_id, ams_slot=ams_slot)
            elif cmd in _SIMPLE_CMDS:
                res = await getattr(adapter, cmd)()
            elif cmd == "custom_gcode":
                gcode = str(data.get("gcode", "")).strip()
                if not gcode:
                    raise ValueError("custom_gcode missing gcode")
                res = await adapter.custom_gcode(gcode)
            elif cmd == "set_temp":
                # Композира се като G-code (M104/M140) — един канал за всички
                # адаптери с custom_gcode; nozzle/bed са опционални поотделно.
                lines = []
                if data.get("nozzle") is not None:
                    lines.append(f"M104 S{int(data['nozzle'])}")
                if data.get("bed") is not None:
                    lines.append(f"M140 S{int(data['bed'])}")
                if not lines:
                    raise ValueError("set_temp needs nozzle and/or bed")
                res = await adapter.custom_gcode("\n".join(lines))
            elif cmd == "light":
                # Chamber light on/off (Bambu system ledctrl). Default on=True.
                res = await adapter.set_light(bool(data.get("on", True)))
            elif cmd == "ams_change_filament":
                # Dedicated AMS load/unload — NOT raw gcode (см. adapter docstring).
                res = await adapter.change_filament(
                    load=bool(data.get("load", True)),
                    ams_id=int(data.get("ams_id", 0)),
                    slot_id=int(data.get("slot_id", 0)),
                    old_temp=int(data.get("old_temp", 220)),
                    new_temp=int(data.get("new_temp", 220)),
                )
            elif cmd == "list_sdcard":
                res = await adapter.list_sdcard(str(data.get("path", "/sdcard/cache")))
            else:
                body = {"cmd_uuid": uuid, "status": "failed",
                        "reason": f"unsupported cmd {cmd}"}
                self._remember(uuid, body)
                self._emit(printer_id, body)
                return
        except Exception as exc:  # noqa: BLE001
            log.exception("cmd %s failed for printer %s", cmd, printer_id)
            body = {"cmd_uuid": uuid, "status": "failed", "reason": str(exc)[:480]}
            self._remember(uuid, body)
            self._emit(printer_id, body)
            return

        status = "success" if res.ok else "failed"
        body = {"cmd_uuid": uuid, "status": status}
        if not res.ok:
            body["reason"] = res.detail[:480]
        if res.printer_response is not None:
            body["printer_response"] = res.printer_response
        self._remember(uuid, body)
        self._emit(printer_id, body)
