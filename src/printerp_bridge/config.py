"""Local encrypted config for PrintERP Bridge.

Storage: ~/.printerp-bridge/config.toml
Encryption: Fernet (AES-128-CBC + HMAC-SHA256), key derived via PBKDF2-HMAC-SHA256
from machine_id + install_salt. Only the mqtt_password field is encrypted; rest is
plaintext TOML so the file remains debuggable.
"""
from __future__ import annotations

import base64
import hashlib
import logging
import os
import platform
import secrets
import subprocess
import tomllib
import uuid
from pathlib import Path
from typing import Any

import tomli_w
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

log = logging.getLogger(__name__)

CONFIG_DIR = Path.home() / ".printerp-bridge"
CONFIG_PATH = CONFIG_DIR / "config.toml"

_KDF_ITERATIONS = 600_000

# Warn once per process when chmod is unavailable (e.g. Windows)
_chmod_warned = False


def _try_chmod(path: Path, mode: int) -> None:
    global _chmod_warned
    try:
        os.chmod(path, mode)
    except (NotImplementedError, PermissionError) as exc:
        if not _chmod_warned:
            log.warning(
                "could not set restrictive perms on %s (%s); on Windows the encrypted "
                "blob is only protected by user NTFS ACL — encryption is your defense",
                path, exc,
            )
            _chmod_warned = True


def get_machine_id() -> str:
    """Returns a stable per-machine identifier."""
    system = platform.system()
    try:
        if system == "Windows":
            import winreg
            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Cryptography",
                0,
                winreg.KEY_READ | winreg.KEY_WOW64_64KEY,
            ) as key:
                val, _ = winreg.QueryValueEx(key, "MachineGuid")
                return str(val)
        if system == "Linux":
            for path in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
                if Path(path).exists():
                    return Path(path).read_text(encoding="utf-8").strip()
        if system == "Darwin":
            out = subprocess.check_output(
                ["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"], text=True
            )
            for line in out.splitlines():
                if "IOPlatformUUID" in line:
                    return line.split('"')[3]
    except Exception:
        pass
    # Fallback — uuid.getnode() uses MAC address (or random if unavailable).
    # TODO(phase-1c): persist fallback id to survive MAC changes / VPN
    return hashlib.sha256(str(uuid.getnode()).encode()).hexdigest()


def _derive_key(machine_id: str, salt_hex: str) -> bytes:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=bytes.fromhex(salt_hex),
        iterations=_KDF_ITERATIONS,
    )
    return base64.urlsafe_b64encode(kdf.derive(machine_id.encode("utf-8")))


def _ensure_dir() -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    _try_chmod(CONFIG_DIR, 0o700)


def load() -> dict[str, Any]:
    """Reads + decrypts config. Returns {} if file missing."""
    if not CONFIG_PATH.exists():
        return {}
    raw = CONFIG_PATH.read_bytes()
    data = tomllib.loads(raw.decode("utf-8"))

    pairing = data.get("pairing")
    if pairing and pairing.get("mqtt_password"):
        salt = data.get("bridge", {}).get("install_salt")
        if not salt:
            raise RuntimeError("config corrupt: install_salt missing")
        f = Fernet(_derive_key(get_machine_id(), salt))
        try:
            pairing["mqtt_password"] = f.decrypt(
                pairing["mqtt_password"].encode("utf-8")
            ).decode("utf-8")
        except InvalidToken as exc:
            raise RuntimeError(
                "config decrypt failed — machine_id changed since pairing?"
            ) from exc
    return data


def save(config: dict[str, Any]) -> None:
    """Encrypts mqtt_password field, writes TOML, sets 0600 perms."""
    _ensure_dir()
    # Deep-ish copy: copy nested dicts and lists-of-dicts properly
    data: dict[str, Any] = {}
    for k, v in config.items():
        if isinstance(v, dict):
            data[k] = dict(v)
        elif isinstance(v, list):
            data[k] = [dict(item) if isinstance(item, dict) else item for item in v]
        else:
            data[k] = v

    bridge = data.setdefault("bridge", {})
    salt = bridge.get("install_salt") or secrets.token_hex(16)
    bridge["install_salt"] = salt
    bridge.setdefault("version", "0.1.0")

    pairing = data.get("pairing")
    if pairing and pairing.get("mqtt_password"):
        f = Fernet(_derive_key(get_machine_id(), salt))
        pairing["mqtt_password"] = f.encrypt(
            pairing["mqtt_password"].encode("utf-8")
        ).decode("utf-8")

    CONFIG_PATH.write_bytes(tomli_w.dumps(data).encode("utf-8"))
    _try_chmod(CONFIG_PATH, 0o600)


def is_paired() -> bool:
    return bool(load().get("pairing"))


def get_pairing() -> dict[str, Any] | None:
    return load().get("pairing")


def set_pairing(claim_response: dict[str, Any]) -> None:
    """Called after pairing.claim() succeeds. Persists creds encrypted."""
    cfg = load()
    cfg["pairing"] = {
        "bridge_id": int(claim_response["bridge_id"]),
        "owner_user_id": int(claim_response["owner_user_id"]),
        "mqtt_username": str(claim_response["mqtt_username"]),
        "mqtt_password": str(claim_response["mqtt_password"]),
        "broker_host": str(claim_response["broker_host"]),
        "broker_port": int(claim_response["broker_port"]),
        "topic_prefix": str(claim_response["topic_prefix"]),
    }
    save(cfg)


def reset() -> None:
    """Wipes config — used to re-pair or rotate creds."""
    if CONFIG_PATH.exists():
        CONFIG_PATH.unlink()
