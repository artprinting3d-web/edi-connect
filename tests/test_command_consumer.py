import asyncio
import json
import pytest

from printerp_bridge.adapters.base import PrinterAdapter, ControlResult
from printerp_bridge.command_consumer import CommandConsumer


class _RecordingAdapter(PrinterAdapter):
    def __init__(self, pid):
        super().__init__(pid, "rec")
        self.calls = []
    async def connect(self): ...
    async def disconnect(self): ...
    def stream_telemetry(self): ...
    async def health_check(self): return True
    async def upload_gcode(self, p, f): self.calls.append(("upload_gcode", p, f)); return ControlResult(True, "uploaded")
    async def start_job(self, rf, jid, ams_slot=-1): self.calls.append(("start_job", rf, jid, ams_slot)); return ControlResult(True, "started")
    async def pause(self): self.calls.append(("pause",)); return ControlResult(True, "paused")
    async def resume(self): self.calls.append(("resume",)); return ControlResult(True, "resumed")
    async def cancel(self): self.calls.append(("cancel",)); return ControlResult(True, "cancelled")


@pytest.mark.asyncio
async def test_dispatch_pause_publishes_ack():
    published = []
    adapter = _RecordingAdapter("7")
    consumer = CommandConsumer(
        topic_prefix="tenants/999999/bridges/42",
        adapter_lookup=lambda pid: adapter if pid == "7" else None,
        publish=lambda topic, payload: published.append((topic, json.loads(payload))),
        download=lambda url, dest: dest,
    )
    await consumer.handle("tenants/999999/bridges/42/cmd/7",
                          json.dumps({"cmd": "pause", "uuid": "u-1", "ts": "t"}).encode())
    assert adapter.calls == [("pause",)]
    assert len(published) == 1
    topic, body = published[0]
    assert topic == "tenants/999999/bridges/42/cmd_ack/7"
    assert body["cmd_uuid"] == "u-1" and body["status"] == "success"


@pytest.mark.asyncio
async def test_duplicate_uuid_is_deduped():
    adapter = _RecordingAdapter("7")
    published = []
    consumer = CommandConsumer("tenants/9/bridges/1",
        adapter_lookup=lambda pid: adapter,
        publish=lambda t, p: published.append((t, json.loads(p))),
        download=lambda url, dest: dest)
    msg = json.dumps({"cmd": "resume", "uuid": "dup", "ts": "t"}).encode()
    await consumer.handle("tenants/9/bridges/1/cmd/7", msg)
    await consumer.handle("tenants/9/bridges/1/cmd/7", msg)
    assert adapter.calls == [("resume",)]
    assert len(published) == 2
    assert all(b["cmd_uuid"] == "dup" for _, b in published)


@pytest.mark.asyncio
async def test_unknown_printer_acks_failure():
    published = []
    consumer = CommandConsumer("tenants/9/bridges/1",
        adapter_lookup=lambda pid: None,
        publish=lambda t, p: published.append((t, json.loads(p))),
        download=lambda url, dest: dest)
    await consumer.handle("tenants/9/bridges/1/cmd/99",
                          json.dumps({"cmd": "pause", "uuid": "u9", "ts": "t"}).encode())
    assert published[0][1]["status"] != "success"
    assert "unknown" in published[0][1]["reason"].lower()


@pytest.mark.asyncio
async def test_unknown_cmd_acks_failure():
    adapter = _RecordingAdapter("7")
    published = []
    consumer = CommandConsumer("tenants/9/bridges/1",
        adapter_lookup=lambda pid: adapter,
        publish=lambda t, p: published.append((t, json.loads(p))),
        download=lambda url, dest: dest)
    await consumer.handle("tenants/9/bridges/1/cmd/7",
                          json.dumps({"cmd": "explode", "uuid": "ux", "ts": "t"}).encode())
    assert adapter.calls == []
    assert published[0][1]["status"] != "success"


@pytest.mark.asyncio
async def test_start_job_downloads_then_uploads_then_starts():
    adapter = _RecordingAdapter("7")
    published, downloaded = [], []
    consumer = CommandConsumer("tenants/9/bridges/1",
        adapter_lookup=lambda pid: adapter,
        publish=lambda t, p: published.append((t, json.loads(p))),
        download=lambda url, dest: (downloaded.append((url, dest)) or dest))
    await consumer.handle("tenants/9/bridges/1/cmd/7", json.dumps({
        "cmd": "start_job", "uuid": "sj", "ts": "t",
        "gcode_url": "https://x/y?sig=1", "job_id": 123,
    }).encode())
    assert downloaded and downloaded[0][0] == "https://x/y?sig=1"
    assert [c[0] for c in adapter.calls] == ["upload_gcode", "start_job"]
    assert published[0][1]["status"] == "success"


@pytest.mark.asyncio
async def test_start_job_uses_filename_and_ams_slot_when_provided():
    """Task 7: the farm scheduler's payload is {gcode_url, job_id, filename,
    ams_slot} — the remote/adapter name must be the real filename (not the
    tmp basename), and ams_slot must reach adapter.start_job."""
    adapter = _RecordingAdapter("7")
    published, downloaded = [], []
    consumer = CommandConsumer("tenants/9/bridges/1",
        adapter_lookup=lambda pid: adapter,
        publish=lambda t, p: published.append((t, json.loads(p))),
        download=lambda url, dest: (downloaded.append((url, dest)) or dest))
    await consumer.handle("tenants/9/bridges/1/cmd/7", json.dumps({
        "cmd": "start_job", "uuid": "sj2", "ts": "t",
        "gcode_url": "https://x/y?sig=1", "job_id": 7,
        "filename": "part.gcode.3mf", "ams_slot": 1,
    }).encode())

    # tmp filename suffix must follow the real filename (.gcode.3mf), not a
    # hardcoded ".gcode" — otherwise a 3MF archive gets truncated/corrupted.
    assert downloaded and downloaded[0][1].endswith(".gcode.3mf")

    up_call = next(c for c in adapter.calls if c[0] == "upload_gcode")
    assert up_call == ("upload_gcode", downloaded[0][1], "part.gcode.3mf")

    start_call = next(c for c in adapter.calls if c[0] == "start_job")
    assert start_call == ("start_job", "part.gcode.3mf", 7, 1)

    assert published[0][1]["status"] == "success"


@pytest.mark.asyncio
async def test_start_job_legacy_two_key_payload_still_works():
    """Backward compatibility: Jobs::start()'s manual-dispatch path only ever
    sends {gcode_url, job_id} (no filename/ams_slot). Must keep working:
    tmp suffix defaults to .gcode, remote name falls back to the tmp
    basename, ams_slot defaults to -1 (AMS disabled)."""
    adapter = _RecordingAdapter("7")
    published, downloaded = [], []
    consumer = CommandConsumer("tenants/9/bridges/1",
        adapter_lookup=lambda pid: adapter,
        publish=lambda t, p: published.append((t, json.loads(p))),
        download=lambda url, dest: (downloaded.append((url, dest)) or dest))
    await consumer.handle("tenants/9/bridges/1/cmd/7", json.dumps({
        "cmd": "start_job", "uuid": "legacy1", "ts": "t",
        "gcode_url": "https://x/y?sig=1", "job_id": 42,
    }).encode())

    assert downloaded and downloaded[0][1].endswith("printerp-legacy1.gcode")

    up_call = next(c for c in adapter.calls if c[0] == "upload_gcode")
    assert up_call[2] == "printerp-legacy1.gcode"   # remote name = tmp basename

    start_call = next(c for c in adapter.calls if c[0] == "start_job")
    assert start_call == ("start_job", "printerp-legacy1.gcode", 42, -1)

    assert published[0][1]["status"] == "success"


@pytest.mark.asyncio
async def test_start_job_tmp_suffix_falls_back_to_url_path_when_no_filename():
    """No 'filename' key, but the gcode_url path itself carries a real
    extension -> tmp suffix should follow the URL, not hardcode .gcode."""
    adapter = _RecordingAdapter("7")
    downloaded = []
    consumer = CommandConsumer("tenants/9/bridges/1",
        adapter_lookup=lambda pid: adapter,
        publish=lambda t, p: None,
        download=lambda url, dest: (downloaded.append((url, dest)) or dest))
    await consumer.handle("tenants/9/bridges/1/cmd/7", json.dumps({
        "cmd": "start_job", "uuid": "urlsuf1", "ts": "t",
        "gcode_url": "https://x/files/Benchy.gcode.3mf?sig=1&exp=2", "job_id": 5,
    }).encode())

    assert downloaded and downloaded[0][1].endswith(".gcode.3mf")


@pytest.mark.asyncio
async def test_adapter_failure_acks_failed():
    class _FailAdapter(_RecordingAdapter):
        async def cancel(self): return ControlResult(False, "printer offline")
    adapter = _FailAdapter("7")
    published = []
    consumer = CommandConsumer("tenants/9/bridges/1",
        adapter_lookup=lambda pid: adapter,
        publish=lambda t, p: published.append((t, json.loads(p))),
        download=lambda url, dest: dest)
    await consumer.handle("tenants/9/bridges/1/cmd/7",
                          json.dumps({"cmd": "cancel", "uuid": "cf", "ts": "t"}).encode())
    assert published[0][1]["status"] != "success"
    assert "offline" in published[0][1]["reason"]


class _GcodeAdapter(_RecordingAdapter):
    async def custom_gcode(self, gcode):
        self.calls.append(("custom_gcode", gcode))
        return ControlResult(True, "gcode publish-нат")


@pytest.mark.asyncio
async def test_custom_gcode_passes_payload_to_adapter():
    adapter = _GcodeAdapter("7")
    published = []
    consumer = CommandConsumer("tenants/9/bridges/1",
        adapter_lookup=lambda pid: adapter,
        publish=lambda t, p: published.append((t, json.loads(p))),
        download=lambda url, dest: dest)
    await consumer.handle("tenants/9/bridges/1/cmd/7",
        json.dumps({"cmd": "custom_gcode", "uuid": "g1", "ts": "t",
                    "gcode": "G91\nG1 X10 F3000\nG90"}).encode())
    assert adapter.calls == [("custom_gcode", "G91\nG1 X10 F3000\nG90")]
    assert published[0][1]["status"] == "success"


@pytest.mark.asyncio
async def test_custom_gcode_empty_fails():
    adapter = _GcodeAdapter("7")
    published = []
    consumer = CommandConsumer("tenants/9/bridges/1",
        adapter_lookup=lambda pid: adapter,
        publish=lambda t, p: published.append((t, json.loads(p))),
        download=lambda url, dest: dest)
    await consumer.handle("tenants/9/bridges/1/cmd/7",
        json.dumps({"cmd": "custom_gcode", "uuid": "g2", "ts": "t", "gcode": "  "}).encode())
    assert adapter.calls == []
    assert published[0][1]["status"] == "failed"


@pytest.mark.asyncio
async def test_set_temp_composes_m104_m140():
    adapter = _GcodeAdapter("7")
    published = []
    consumer = CommandConsumer("tenants/9/bridges/1",
        adapter_lookup=lambda pid: adapter,
        publish=lambda t, p: published.append((t, json.loads(p))),
        download=lambda url, dest: dest)
    await consumer.handle("tenants/9/bridges/1/cmd/7",
        json.dumps({"cmd": "set_temp", "uuid": "t1", "ts": "t",
                    "nozzle": 215, "bed": 60}).encode())
    assert adapter.calls == [("custom_gcode", "M104 S215\nM140 S60")]
    assert published[0][1]["status"] == "success"


@pytest.mark.asyncio
async def test_set_temp_nozzle_only():
    adapter = _GcodeAdapter("7")
    published = []
    consumer = CommandConsumer("tenants/9/bridges/1",
        adapter_lookup=lambda pid: adapter,
        publish=lambda t, p: published.append((t, json.loads(p))),
        download=lambda url, dest: dest)
    await consumer.handle("tenants/9/bridges/1/cmd/7",
        json.dumps({"cmd": "set_temp", "uuid": "t2", "ts": "t", "nozzle": 200}).encode())
    assert adapter.calls == [("custom_gcode", "M104 S200")]


@pytest.mark.asyncio
async def test_set_temp_without_values_fails():
    adapter = _GcodeAdapter("7")
    published = []
    consumer = CommandConsumer("tenants/9/bridges/1",
        adapter_lookup=lambda pid: adapter,
        publish=lambda t, p: published.append((t, json.loads(p))),
        download=lambda url, dest: dest)
    await consumer.handle("tenants/9/bridges/1/cmd/7",
        json.dumps({"cmd": "set_temp", "uuid": "t3", "ts": "t"}).encode())
    assert published[0][1]["status"] == "failed"
