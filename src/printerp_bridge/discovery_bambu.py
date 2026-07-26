"""Bambu Lab LAN-mode discovery via TCP port-scan + TLS certificate inspection.

Why this exists (and why mDNS is not enough):
  Bambu printers announce themselves over SSDP (not mDNS/Bonjour) and, on many
  home/office networks, that multicast is dropped by AP client-isolation. As a
  result the zeroconf browser in `discovery.py` never sees a Bambu unit. To make
  discovery *automatic* — the product requirement "users must not type IPs" — we
  instead sweep the local /24 for the Bambu MQTT port (8883/TLS) and read the
  device serial straight out of the TLS certificate's Common Name.

  The serial is enough to (a) identify the model (from its prefix) and (b) let
  the bridge subscribe to `device/{serial}/report`. The only thing we cannot
  auto-obtain is the 8-digit **LAN access code** — that is Bambu's deliberate
  security boundary, so discovered units are flagged `needs_access_code` and the
  UI asks for it once.

This module reuses the `DiscoveredPrinter` dataclass from `discovery.py`, so its
results merge cleanly with the mDNS results in the web `/discover` endpoint.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import socket
import ssl

from cryptography import x509
from cryptography.x509.oid import NameOID

from printerp_bridge.discovery import DiscoveredPrinter

log = logging.getLogger(__name__)

BAMBU_MQTT_PORT = 8883

# Bambu device serials are 15 chars, uppercase alphanumeric. Be a little lenient
# on length so a future SKU with a slightly different serial still validates.
_SERIAL_RE = re.compile(r"^[0-9A-Z]{12,18}$")

# Serial-prefix -> catalog model name. Only prefixes we are confident about are
# mapped exactly (these cover the printers we ship support for); anything else
# falls back to a generic name and the user picks the exact model in the app.
# Names are chosen to *contain* the catalog model string so Marshrut's
# name-match (ERP name vs picked catalog printer) lights up the live badge.
BAMBU_SERIAL_PREFIXES: dict[str, str] = {
    "00M": "X1 Carbon",
    "00W": "X1",
    "01S": "P1P",
    "01P": "P1S",
    "03W": "A1",
    "039": "A1 mini",
}


def guess_bambu_model(serial: str) -> str:
    """Best-effort model name from a Bambu serial's 3-char prefix."""
    return BAMBU_SERIAL_PREFIXES.get((serial or "")[:3], "Printer")


def local_ipv4_subnets() -> list[ipaddress.IPv4Network]:
    """Detect the /24 subnet(s) this host is attached to.

    Uses the "connect a UDP socket to a public IP" trick to learn the primary
    egress interface address without sending any packets, then widens to /24.
    Returns an empty list if no routable IPv4 is found (e.g. offline).
    """
    subnets: dict[str, ipaddress.IPv4Network] = {}
    probes = ("8.8.8.8", "1.1.1.1")
    for target in probes:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                s.connect((target, 80))
                ip = s.getsockname()[0]
            finally:
                s.close()
        except OSError:
            continue
        addr = ipaddress.ip_address(ip)
        if addr.is_loopback or not addr.is_private:
            continue
        net = ipaddress.ip_network(f"{ip}/24", strict=False)
        subnets[str(net)] = net
    return list(subnets.values())


async def _tcp_open(host: str, port: int, timeout: float) -> bool:
    """True if a TCP connection to host:port completes within `timeout`."""
    try:
        fut = asyncio.open_connection(host, port)
        reader, writer = await asyncio.wait_for(fut, timeout=timeout)
    except (asyncio.TimeoutError, OSError):
        return False
    try:
        writer.close()
        try:
            await asyncio.wait_for(writer.wait_closed(), timeout=0.5)
        except (asyncio.TimeoutError, OSError):
            pass
    except Exception:  # pragma: no cover - close best-effort
        pass
    return True


def _cert_common_name(host: str, port: int, timeout: float) -> str | None:
    """Blocking TLS handshake (no verification) returning the peer cert CN.

    Bambu's device certificate is self-signed under the BBL CA and carries the
    printer serial as its Common Name, so CERT_NONE is expected here — we are
    reading an identity out of the cert, not trusting it for a session.
    """
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        with socket.create_connection((host, port), timeout=timeout) as sock:
            with ctx.wrap_socket(sock, server_hostname=host) as ssock:
                der = ssock.getpeercert(binary_form=True)
    except (OSError, ssl.SSLError):
        return None
    if not der:
        return None
    try:
        cert = x509.load_der_x509_certificate(der)
        cn = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
    except Exception:  # pragma: no cover - malformed cert
        return None
    return cn[0].value if cn else None


async def _probe_host(host: str, connect_timeout: float, tls_timeout: float,
                      sem: asyncio.Semaphore) -> DiscoveredPrinter | None:
    """Port-check one host and, if 8883 is open, read its Bambu serial."""
    async with sem:
        if not await _tcp_open(host, BAMBU_MQTT_PORT, connect_timeout):
            return None
        serial = await asyncio.to_thread(
            _cert_common_name, host, BAMBU_MQTT_PORT, tls_timeout
        )
    if not serial or not _SERIAL_RE.match(serial):
        # Port open but not a Bambu (some other MQTT/TLS service) — skip.
        if serial:
            log.debug("8883 open on %s but CN %r is not a Bambu serial", host, serial)
        return None
    model = guess_bambu_model(serial)
    return DiscoveredPrinter(
        service_name=f"bambu-{serial}",
        service_type="_bambu-portscan._tcp",
        adapter="bambu_lan",
        name=f"Bambu Lab {model}",
        host=host,
        port=BAMBU_MQTT_PORT,
        serial=serial,
        properties={
            "serial": serial,
            "model": model,
            "needs_access_code": True,
            "source": "bambu-portscan",
        },
    )


async def discover_bambu_lan(
    timeout_s: float = 5.0,
    subnets: list[ipaddress.IPv4Network] | None = None,
    connect_timeout: float = 0.6,
    tls_timeout: float = 2.0,
    concurrency: int = 128,
    max_hosts: int = 1024,
) -> list[DiscoveredPrinter]:
    """Sweep the local /24(s) for Bambu printers (open 8883 + serial-bearing cert).

    Returns a deduped-by-serial list of DiscoveredPrinter. `timeout_s` is an
    overall wall-clock budget; scanning is aborted (returning what was found so
    far) if it is exceeded. `subnets` may be injected for tests.
    """
    nets = subnets if subnets is not None else local_ipv4_subnets()
    if not nets:
        log.info("bambu discovery: no private IPv4 subnet detected; skipping scan")
        return []

    hosts: list[str] = []
    for net in nets:
        for h in net.hosts():
            hosts.append(str(h))
            if len(hosts) >= max_hosts:
                break
        if len(hosts) >= max_hosts:
            log.warning("bambu discovery: host list capped at %d", max_hosts)
            break

    sem = asyncio.Semaphore(concurrency)
    tasks = [
        asyncio.create_task(_probe_host(h, connect_timeout, tls_timeout, sem))
        for h in hosts
    ]
    try:
        done = await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True),
                                      timeout=timeout_s)
    except asyncio.TimeoutError:
        log.warning("bambu discovery: scan exceeded %.1fs budget", timeout_s)
        done = [t.result() if t.done() and not t.cancelled() and not t.exception()
                else None for t in tasks]
        for t in tasks:
            if not t.done():
                t.cancel()

    found: dict[str, DiscoveredPrinter] = {}
    for item in done:
        if isinstance(item, DiscoveredPrinter):
            found[item.serial or item.host] = item
    return list(found.values())
