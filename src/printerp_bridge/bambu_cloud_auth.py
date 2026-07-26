"""Bambu Cloud authentication + device listing.

Bambu's local (LAN) MQTT blocks arbitrary G-code on recent firmware, so homing
and moves must go over the CLOUD MQTT channel, which is authenticated with the
account access token and is privileged (the same channel Bambu Studio / Handy
use). This module logs in, obtains that token, and persists it (encrypted, via
the bridge config) so the BambuCloudAdapter can connect.

Endpoints (community-documented via github.com/Doridian/OpenBambuAPI):
  POST /v1/user-service/user/login              {account, password} | {account, code}
  POST /v1/user-service/user/sendemail/code     {email, type:"codeLogin"}
  GET  /v1/iot-service/api/user/bind            -> bound devices (serial/name/model)

Login may require an emailed verification code (Bambu often forces this): call
request_verify_code(), then login(account, code=<emailed code>). TFA (tfaKey)
is not automated here — if returned, the user must use LAN mode or Bambu Studio.

No third-party HTTP dep — uses urllib. The password is used once to fetch the
token and never stored; only the token (+ refresh token + uid) is persisted.
"""
from __future__ import annotations

import base64
import json
import logging
import urllib.error
import urllib.request
from typing import Any

from printerp_bridge import config as cfg

log = logging.getLogger(__name__)

REGIONS: dict[str, dict[str, str]] = {
    "us": {"api": "https://api.bambulab.com", "mqtt": "us.mqtt.bambulab.com"},
    "cn": {"api": "https://api.bambulab.cn", "mqtt": "cn.mqtt.bambulab.com"},
}
_UA = "printerp-bridge/1.0 (bambu-cloud)"


def _post(url: str, body: dict, token: str | None = None) -> dict[str, Any]:
    data = json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("User-Agent", _UA)
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            raw = r.read().decode()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        return {"_http_error": e.code, "_body": e.read().decode(errors="replace")[:600]}
    except urllib.error.URLError as e:
        return {"_error": str(e.reason)}


def _get(url: str, token: str) -> dict[str, Any]:
    req = urllib.request.Request(url, method="GET")
    req.add_header("Authorization", "Bearer " + token)
    req.add_header("User-Agent", _UA)
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return {"_http_error": e.code, "_body": e.read().decode(errors="replace")[:600]}
    except urllib.error.URLError as e:
        return {"_error": str(e.reason)}


def request_verify_code(account: str, region: str = "us") -> dict[str, Any]:
    """Ask Bambu to email a login verification code to `account`."""
    api = REGIONS[region]["api"]
    return _post(f"{api}/v1/user-service/user/sendemail/code",
                 {"email": account, "type": "codeLogin"})


def login(account: str, password: str | None = None, code: str | None = None,
          region: str = "us") -> dict[str, Any]:
    """Log in with password OR emailed code. Returns the raw Bambu response
    (accessToken / refreshToken / tfaKey / loginType / ...)."""
    api = REGIONS[region]["api"]
    body: dict[str, Any] = {"account": account}
    if code:
        body["code"] = code
    elif password:
        body["password"] = password
    else:
        raise ValueError("login requires either password or code")
    return _post(f"{api}/v1/user-service/user/login", body)


def decode_uid(access_token: str) -> str | None:
    """Extract the cloud MQTT username (`u_<uid>`) from the JWT payload.
    No signature check — we only need the identity claim to build the username."""
    try:
        payload = access_token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        data = json.loads(base64.urlsafe_b64decode(payload))
    except Exception:
        return None
    # Bambu tokens carry the mqtt username directly under "username" (e.g. u_1234567)
    return data.get("username") or (f"u_{data['uid']}" if data.get("uid") else None)


def list_devices(access_token: str, region: str = "us") -> list[dict[str, Any]]:
    """Return the account's bound devices (serial/name/model/access code)."""
    api = REGIONS[region]["api"]
    res = _get(f"{api}/v1/iot-service/api/user/bind", access_token)
    return res.get("devices", []) if isinstance(res, dict) else []


def save_credentials(account: str, access_token: str, refresh_token: str,
                     username: str, region: str = "us") -> None:
    """Persist cloud creds into the (encrypted) bridge config. Never stores the
    password."""
    config = cfg.load()
    config["bambu_cloud"] = {
        "account": account,
        "access_token": access_token,
        "refresh_token": refresh_token or "",
        "username": username,
        "region": region,
    }
    cfg.save(config)


def load_credentials() -> dict[str, Any] | None:
    """Return stored cloud creds, or None if not logged in."""
    creds = cfg.load().get("bambu_cloud")
    if creds and creds.get("access_token") and creds.get("username"):
        return creds
    return None


def complete_login_and_store(account: str, password: str | None = None,
                             code: str | None = None, region: str = "us") -> dict[str, Any]:
    """High-level: log in, derive uid, persist creds. Returns a status dict:
      {status: "ok", username, devices}                       -> logged in + saved
      {status: "need_code"}                                   -> code emailed; call again with code
      {status: "tfa_required"}                                -> account has 2FA; not automated
      {status: "error", detail}                               -> failed
    """
    resp = login(account, password=password, code=code, region=region)

    if resp.get("_http_error") or resp.get("_error"):
        return {"status": "error", "detail": resp}

    token = resp.get("accessToken") or ""
    login_type = resp.get("loginType") or ""

    if not token and (login_type == "verifyCode" or resp.get("tfaKey") in (None, "")):
        # Password accepted but Bambu wants an emailed code (very common now).
        if not code:
            sent = request_verify_code(account, region=region)
            if sent.get("_http_error") or sent.get("_error"):
                return {"status": "error", "detail": sent}
            return {"status": "need_code"}
        return {"status": "error", "detail": "code rejected or expired"}

    if not token and resp.get("tfaKey"):
        return {"status": "tfa_required", "detail": "account has 2FA; use LAN mode / Bambu Studio"}

    if not token:
        return {"status": "error", "detail": resp}

    username = decode_uid(token)
    if not username:
        return {"status": "error", "detail": "could not decode uid from token"}

    save_credentials(account, token, resp.get("refreshToken", ""), username, region)
    devices = list_devices(token, region=region)
    return {"status": "ok", "username": username,
            "devices": [{"dev_id": d.get("dev_id"), "name": d.get("name"),
                         "model": d.get("dev_model_name") or d.get("dev_product_name")}
                        for d in devices]}
