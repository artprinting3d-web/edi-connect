"""mDNS / Bonjour / Avahi discovery of printers on the local network.

Scans for known service types and returns DiscoveredPrinter records that the
web UI can present for one-click adding.

Supported service types (Phase 1c-B):
  _moonraker._tcp.local.   -> Klipper/Moonraker (adapter="moonraker")

Future (Phase 2):
  _prusalink._tcp.local.   -> Prusa MK3S+/MK4/XL/Mini (adapter="prusalink")
  _octoprint._tcp.local.   -> OctoPrint (adapter="octoprint")
  _bambulab._tcp.local.    -> Bambu Lab LAN mode (adapter="bambu_lan")
"""
from __future__ import annotations

import asyncio
import logging
import socket
from dataclasses import dataclass, field
from typing import Any

from zeroconf import ServiceStateChange
from zeroconf.asyncio import AsyncServiceBrowser, AsyncZeroconf

from printerp_bridge.adapters import MDNS_SERVICE_TYPES as SERVICE_TYPE_TO_ADAPTER

log = logging.getLogger(__name__)


@dataclass
class DiscoveredPrinter:
    """Single printer found via mDNS."""
    service_name: str               # full mDNS instance name (used as stable id)
    service_type: str               # e.g. "_moonraker._tcp.local."
    adapter: str                    # mapped from service_type
    name: str                       # human-friendly instance name (stripped of suffix)
    host: str                       # IP or .local hostname
    port: int
    serial: str = ""                # device serial (Bambu port-scan); "" for mDNS hits
    properties: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "service_name": self.service_name,
            "service_type": self.service_type,
            "adapter": self.adapter,
            "name": self.name,
            "host": self.host,
            "port": self.port,
            "serial": self.serial,
            "properties": self.properties,
        }


async def discover_printers(timeout_s: float = 3.0) -> list[DiscoveredPrinter]:
    """Browse for all supported service types for `timeout_s` seconds.

    Returns a deduped list of DiscoveredPrinter (one per service_name; latest
    info wins on collision).
    """
    finds: dict[str, DiscoveredPrinter] = {}
    pending_tasks: set[asyncio.Task] = set()
    aiozc = AsyncZeroconf()

    try:
        browsers: list[AsyncServiceBrowser] = []
        for service_type, adapter in SERVICE_TYPE_TO_ADAPTER.items():
            handler = _make_handler(aiozc, finds, adapter, pending_tasks)
            browsers.append(
                AsyncServiceBrowser(aiozc.zeroconf, service_type, handlers=[handler])
            )

        await asyncio.sleep(timeout_s)

        for browser in browsers:
            await browser.async_cancel()

        # Wait for any in-flight resolve tasks to complete before closing
        if pending_tasks:
            await asyncio.gather(*pending_tasks, return_exceptions=True)
    finally:
        await aiozc.async_close()

    return list(finds.values())


async def discover_all(timeout_s: float = 5.0) -> list[DiscoveredPrinter]:
    """Run every discovery strategy concurrently and merge the results.

    Currently: mDNS (Moonraker/Prusa/OctoPrint) + Bambu LAN TCP port-scan.
    Bambu is imported lazily so a mDNS-only build (or a machine where the scan
    would be undesirable) never pays for it unless this entry point is used.

    Dedupe key is (adapter, host, serial|port) so the same physical unit found
    by two strategies collapses to one row.
    """
    from printerp_bridge.discovery_bambu import discover_bambu_lan

    results = await asyncio.gather(
        discover_printers(timeout_s=min(timeout_s, 3.0)),
        discover_bambu_lan(timeout_s=timeout_s),
        return_exceptions=True,
    )

    merged: dict[tuple, DiscoveredPrinter] = {}
    for res in results:
        if isinstance(res, BaseException):
            log.warning("a discovery strategy failed: %s", res)
            continue
        for p in res:
            key = (p.adapter, p.host, p.serial or p.port)
            merged[key] = p
    return list(merged.values())


def _make_handler(aiozc: AsyncZeroconf, finds: dict, adapter: str, pending_tasks: set):
    """Returns a zeroconf-compatible handler closure."""

    def _handler(zeroconf, service_type, name, state_change):
        if state_change is not ServiceStateChange.Added:
            return
        task = asyncio.create_task(_resolve(aiozc, service_type, name, adapter, finds))
        pending_tasks.add(task)
        task.add_done_callback(pending_tasks.discard)

    return _handler


async def _resolve(
    aiozc: AsyncZeroconf,
    service_type: str,
    name: str,
    adapter: str,
    finds: dict[str, DiscoveredPrinter],
) -> None:
    """Resolve a service instance to host/port + record it."""
    try:
        info = await aiozc.async_get_service_info(service_type, name, timeout=2000)
    except Exception:
        log.debug("resolve failed for %s", name)
        return
    if info is None:
        return

    # Collect all parseable addresses; prefer IPv4 for compat
    ipv4_addrs = []
    ipv6_addrs = []
    for raw in info.addresses:
        if len(raw) == 4:
            try:
                ipv4_addrs.append(socket.inet_ntoa(raw))
            except OSError:
                pass
        elif len(raw) == 16:
            try:
                ipv6_addrs.append(socket.inet_ntop(socket.AF_INET6, raw))
            except OSError:
                pass

    addr = None
    if ipv4_addrs:
        addr = ipv4_addrs[0]
    elif ipv6_addrs:
        addr = ipv6_addrs[0]
    elif info.server:
        addr = info.server.rstrip(".")
        log.info("discovery: using mDNS hostname %r (may not resolve on Windows without Bonjour)", addr)

    if addr is None:
        return

    # Pretty name: strip "._moonraker._tcp.local." suffix
    pretty = name.replace(f".{service_type}", "")

    properties = {}
    for k, v in (info.properties or {}).items():
        try:
            properties[k.decode("utf-8")] = v.decode("utf-8") if v else ""
        except (AttributeError, UnicodeDecodeError) as exc:
            log.debug("skipped non-utf8 property %r: %s", k, exc)

    finds[name] = DiscoveredPrinter(
        service_name=name,
        service_type=service_type,
        adapter=adapter,
        name=pretty,
        host=addr,
        port=info.port or 0,
        properties=properties,
    )
