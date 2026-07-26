"""Tests for mDNS discovery wrapper.

Uses zeroconf's own ServiceInfo to publish a fake _moonraker._tcp service
on loopback, then verifies our discovery wrapper finds it.
"""
from __future__ import annotations

import asyncio
import socket

import pytest
from zeroconf import IPVersion, ServiceInfo
from zeroconf.asyncio import AsyncZeroconf

from printerp_bridge.discovery import DiscoveredPrinter, discover_printers


@pytest.mark.asyncio
async def test_discovery_finds_moonraker_service(unused_tcp_port):
    """Publish a fake _moonraker._tcp service, verify our discovery picks it up."""
    aiozc = AsyncZeroconf()
    info = ServiceInfo(
        type_="_moonraker._tcp.local.",
        name="Test Voron._moonraker._tcp.local.",
        addresses=[socket.inet_aton("127.0.0.1")],
        port=unused_tcp_port,
        properties={b"version": b"0.9.3", b"model": b"voron-2.4"},
        server="testvoron.local.",
    )
    try:
        await aiozc.async_register_service(info)
        # Give the announcer a moment to propagate
        await asyncio.sleep(0.5)

        found = await discover_printers(timeout_s=2.0)
        moonraker_finds = [p for p in found if p.adapter == "moonraker"]
        assert len(moonraker_finds) >= 1, f"expected ≥1 Moonraker, got: {found}"
        match = next((p for p in moonraker_finds if "Test Voron" in p.name), None)
        assert match is not None, f"Test Voron not in finds: {moonraker_finds}"
        assert match.host in ("127.0.0.1", "testvoron.local.", "testvoron.local")
        assert match.port == unused_tcp_port
        assert match.service_type == "_moonraker._tcp.local."
    finally:
        await aiozc.async_unregister_service(info)
        await aiozc.async_close()


@pytest.mark.asyncio
async def test_discovery_returns_empty_when_no_services():
    """No printers on the network -> empty list (not error)."""
    found = await discover_printers(timeout_s=1.0)
    moonraker = [p for p in found if p.adapter == "moonraker"]
    # Could be empty OR contain other dev-environment Moonrakers (real Klipper on dev LAN).
    # Just verify the function returns a list without raising.
    assert isinstance(found, list)
    for p in found:
        assert isinstance(p, DiscoveredPrinter)


@pytest.mark.asyncio
async def test_discovery_dedupes_same_service_announced_multiple_times(unused_tcp_port):
    """One physical printer announces on IPv4 + IPv6 — should appear once."""
    aiozc = AsyncZeroconf(ip_version=IPVersion.All)
    info = ServiceInfo(
        type_="_moonraker._tcp.local.",
        name="DupeTest._moonraker._tcp.local.",
        addresses=[socket.inet_aton("127.0.0.1")],
        port=unused_tcp_port,
        properties={},
    )
    try:
        await aiozc.async_register_service(info)
        await asyncio.sleep(0.5)
        found = await discover_printers(timeout_s=2.0)
        dupes = [p for p in found if "DupeTest" in p.name]
        # Discovery may see IPv4 + IPv6 — but should dedupe by service_name
        assert len(dupes) <= 1, f"expected ≤1 (deduped), got {len(dupes)}: {dupes}"
    finally:
        await aiozc.async_unregister_service(info)
        await aiozc.async_close()


def test_discovered_printer_is_dataclass():
    p = DiscoveredPrinter(
        service_name="Voron._moonraker._tcp.local.",
        service_type="_moonraker._tcp.local.",
        adapter="moonraker",
        name="Voron",
        host="192.168.1.50",
        port=7125,
        properties={"version": "0.9.3"},
    )
    assert p.adapter == "moonraker"
    assert p.host == "192.168.1.50"


def test_discovered_printer_to_dict_serializable():
    import json
    p = DiscoveredPrinter(
        service_name="x", service_type="_moonraker._tcp.local.", adapter="moonraker",
        name="y", host="h", port=7125, properties={"k": "v"},
    )
    d = p.to_dict()
    assert d["adapter"] == "moonraker"
    json.dumps(d)  # must be JSON-serializable
