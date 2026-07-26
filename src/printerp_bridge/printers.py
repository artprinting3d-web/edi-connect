"""PrinterRegistry — stored list of printers in local Bridge config.

Printers are stored as a TOML array of tables (`[[printers]]`) inside the same
~/.printerp-bridge/config.toml that holds pairing creds. No encryption — the
fields here are non-sensitive metadata (host, port, optional API key).
"""
from __future__ import annotations

import secrets
import time
from typing import Any

from printerp_bridge import config as cfg
from printerp_bridge.adapters import ADAPTERS

SUPPORTED_ADAPTERS = set(ADAPTERS.keys())


def list_printers() -> list[dict[str, Any]]:
    """Returns the stored printers, or [] if none."""
    return list(cfg.load().get("printers", []))


def get_printer(printer_id: str) -> dict[str, Any] | None:
    for p in list_printers():
        if p["id"] == printer_id:
            return p
    return None


def add_printer(
    name: str,
    adapter: str,
    host: str,
    port: int,
    api_key: str = "",
    serial_number: str = "",  # used by adapters that need serial (bambu_lan)
) -> str:
    """Append a new printer entry. Returns the generated printer_id.

    Raises ValueError if `adapter` is not in SUPPORTED_ADAPTERS.
    """
    if adapter not in SUPPORTED_ADAPTERS:
        raise ValueError(
            f"unknown adapter {adapter!r}; supported: {sorted(SUPPORTED_ADAPTERS)}"
        )

    # Numeric ID — must match PHP consumer regex /^\d+$/ + fit BIGINT UNSIGNED.
    # 53 bits = safe for JavaScript Number too (browser UI).
    printer_id = str(secrets.randbits(53))
    # NOTE: api_key stored as plaintext in TOML. Moonraker API keys grant local LAN
    # access only (printer must be on same LAN as Bridge), so threat model is
    # low-risk. Will Fernet-encrypt in Phase 1c-C alongside browser session creds.

    config = cfg.load()
    printers = list(config.get("printers", []))
    printers.append(
        {
            "id": printer_id,
            "name": name,
            "adapter": adapter,
            "host": host,
            "port": int(port),
            "api_key": api_key,
            "serial_number": serial_number,
            "enabled": True,
            "added_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
    )
    config["printers"] = printers
    cfg.save(config)
    return printer_id


def remove_printer(printer_id: str) -> None:
    """Removes printer by id. No-op if id not found."""
    config = cfg.load()
    printers = [p for p in config.get("printers", []) if p["id"] != printer_id]
    config["printers"] = printers
    cfg.save(config)
