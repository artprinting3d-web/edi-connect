"""Tests for Bambu Cloud auth + control adapter (offline; network mocked)."""
from __future__ import annotations

import base64
import json
from unittest.mock import MagicMock

import pytest

from printerp_bridge import bambu_cloud_auth as auth
from printerp_bridge.adapters.bambu_cloud import BambuCloudAdapter


def _fake_jwt(payload: dict) -> str:
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()
    return f"header.{body}.sig"


def test_decode_uid_from_username_claim():
    tok = _fake_jwt({"username": "u_1234567"})
    assert auth.decode_uid(tok) == "u_1234567"


def test_decode_uid_from_uid_claim():
    tok = _fake_jwt({"uid": 42})
    assert auth.decode_uid(tok) == "u_42"


def test_decode_uid_bad_token():
    assert auth.decode_uid("not-a-jwt") is None


def test_complete_login_ok(monkeypatch):
    tok = _fake_jwt({"username": "u_777"})
    monkeypatch.setattr(auth, "login", lambda *a, **k: {"accessToken": tok, "refreshToken": "r"})
    monkeypatch.setattr(auth, "list_devices", lambda *a, **k: [
        {"dev_id": "01S00X000000000", "name": "P1P", "dev_model_name": "P1P"}])
    saved = {}
    monkeypatch.setattr(auth, "save_credentials",
                        lambda *a, **k: saved.update({"a": a, "k": k}))
    res = auth.complete_login_and_store("me@x.com", password="pw")
    assert res["status"] == "ok"
    assert res["username"] == "u_777"
    assert res["devices"][0]["serial" if "serial" in res["devices"][0] else "dev_id"]
    assert saved  # persisted


def test_complete_login_needs_code(monkeypatch):
    monkeypatch.setattr(auth, "login",
                        lambda *a, **k: {"accessToken": "", "loginType": "verifyCode"})
    monkeypatch.setattr(auth, "request_verify_code", lambda *a, **k: {})
    res = auth.complete_login_and_store("me@x.com", password="pw")
    assert res["status"] == "need_code"


def test_complete_login_tfa(monkeypatch):
    monkeypatch.setattr(auth, "login",
                        lambda *a, **k: {"accessToken": "", "tfaKey": "abc"})
    res = auth.complete_login_and_store("me@x.com", password="pw")
    assert res["status"] == "tfa_required"


def test_complete_login_http_error(monkeypatch):
    monkeypatch.setattr(auth, "login", lambda *a, **k: {"_http_error": 401, "_body": "bad"})
    res = auth.complete_login_and_store("me@x.com", password="pw")
    assert res["status"] == "error"


def _adapter(monkeypatch):
    monkeypatch.setattr(auth, "load_credentials", lambda: None)
    return BambuCloudAdapter(
        printer_id="1000000000000001", name="Bambu Lab P1P",
        serial_number="01S00X000000000", username="u_777", access_token="tok")


def test_adapter_requires_serial(monkeypatch):
    monkeypatch.setattr(auth, "load_credentials", lambda: None)
    with pytest.raises(ValueError):
        BambuCloudAdapter(printer_id="1", name="P", serial_number="",
                          username="u_1", access_token="t")


def test_adapter_requires_credentials(monkeypatch):
    monkeypatch.setattr(auth, "load_credentials", lambda: None)
    with pytest.raises(ValueError):
        BambuCloudAdapter(printer_id="1", name="P", serial_number="S")


def test_adapter_uses_cloud_broker(monkeypatch):
    a = _adapter(monkeypatch)
    assert a.host == "us.mqtt.bambulab.com"
    assert a.port == 8883
    assert a._cloud_username == "u_777"


def test_adapter_reads_creds_from_config(monkeypatch):
    monkeypatch.setattr(auth, "load_credentials", lambda: {
        "username": "u_config", "access_token": "cfgtok", "region": "us"})
    a = BambuCloudAdapter(printer_id="1", name="P", serial_number="S")
    assert a._cloud_username == "u_config"
    assert a._cloud_token == "cfgtok"


@pytest.mark.asyncio
async def test_home_publishes_g28(monkeypatch):
    a = _adapter(monkeypatch)
    client = MagicMock()
    a._client = client
    res = await a.home()
    assert res.ok is True
    topic, payload = client.publish.call_args[0][0], client.publish.call_args[0][1]
    assert topic == "device/01S00X000000000/request"
    body = json.loads(payload)
    assert body["print"]["command"] == "gcode_line"
    assert body["print"]["param"].strip() == "G28"


@pytest.mark.asyncio
async def test_send_gcode_appends_newline(monkeypatch):
    a = _adapter(monkeypatch)
    a._client = MagicMock()
    res = await a.send_gcode("G28")
    assert res.ok is True
    payload = json.loads(a._client.publish.call_args[0][1])
    assert payload["print"]["param"] == "G28\n"


@pytest.mark.asyncio
async def test_home_via_command_consumer(monkeypatch):
    # "home" must be a recognised simple command dispatched to adapter.home()
    from printerp_bridge.command_consumer import _SIMPLE_CMDS
    assert "home" in _SIMPLE_CMDS
    a = _adapter(monkeypatch)
    a._client = MagicMock()
    # getattr(adapter, "home")() is how the consumer invokes it
    res = await getattr(a, "home")()
    assert res.ok is True
