"""HTTP client for claiming a pairing code against PrintERP cloud."""
from __future__ import annotations

import requests

DEFAULT_API_ROOT = "https://edufacturing.com/wp-json/edufacturing/v1"
DEFAULT_TIMEOUT = 15.0


class PairingError(Exception):
    """Base for all pairing errors."""


class CodeInvalid(PairingError):
    """Pairing code unknown (HTTP 404)."""


class CodeConsumed(PairingError):
    """Pairing code already used (HTTP 409)."""


class CodeExpired(PairingError):
    """Pairing code expired (HTTP 410)."""


class RateLimited(PairingError):
    """Too many claim attempts from this IP (HTTP 429)."""


def claim(
    code: str,
    machine_id: str,
    os_type: str,
    bridge_version: str = "0.1.0",
    api_root: str = DEFAULT_API_ROOT,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict:
    """Claim a pairing code; returns claim response dict on success."""
    url = api_root.rstrip("/") + "/printerp/bridges/claim"
    body = {
        "code": code,
        "machine_id": machine_id,
        "os_type": os_type,
        "bridge_version": bridge_version,
    }
    headers = {"User-Agent": f"printerp-bridge/{bridge_version}"}
    resp = requests.post(url, json=body, headers=headers, timeout=timeout)

    if resp.status_code == 200:
        return resp.json()
    if resp.status_code == 404:
        raise CodeInvalid("Pairing code not found")
    if resp.status_code == 409:
        raise CodeConsumed("Pairing code already used")
    if resp.status_code == 410:
        raise CodeExpired("Pairing code expired")
    if resp.status_code == 429:
        raise RateLimited("Too many attempts; try again in a minute")

    raise PairingError(f"Unexpected status {resp.status_code}: {resp.text[:200]}")
