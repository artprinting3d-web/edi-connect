"""Tests for Bambu LAN port-scan discovery (offline; network fully mocked)."""
from __future__ import annotations

import ipaddress

import pytest

from printerp_bridge import discovery_bambu as db
from printerp_bridge.discovery import DiscoveredPrinter


def test_guess_bambu_model_known_prefixes():
    assert db.guess_bambu_model("00M09D461802825") == "X1 Carbon"
    assert db.guess_bambu_model("01S00X000000000") == "P1P"
    assert db.guess_bambu_model("039ABC...") == "A1 mini"


def test_guess_bambu_model_unknown_prefix_falls_back():
    assert db.guess_bambu_model("ZZZ123456789012") == "Printer"
    assert db.guess_bambu_model("") == "Printer"


@pytest.mark.asyncio
async def test_discover_bambu_lan_finds_printer(monkeypatch):
    net = ipaddress.ip_network("192.168.50.0/30")  # hosts: .1, .2
    open_host = "192.168.50.2"
    serial = "01S00X000000000"

    async def fake_tcp_open(host, port, timeout):
        return host == open_host

    def fake_cn(host, port, timeout):
        return serial if host == open_host else None

    monkeypatch.setattr(db, "_tcp_open", fake_tcp_open)
    monkeypatch.setattr(db, "_cert_common_name", fake_cn)

    found = await db.discover_bambu_lan(subnets=[net], timeout_s=5.0)

    assert len(found) == 1
    p = found[0]
    assert isinstance(p, DiscoveredPrinter)
    assert p.adapter == "bambu_lan"
    assert p.host == open_host
    assert p.serial == serial
    assert p.name == "Bambu Lab P1P"
    assert p.port == db.BAMBU_MQTT_PORT
    assert p.properties["needs_access_code"] is True
    assert p.properties["model"] == "P1P"


@pytest.mark.asyncio
async def test_discover_skips_non_bambu_tls_service(monkeypatch):
    net = ipaddress.ip_network("192.168.50.0/30")

    async def fake_tcp_open(host, port, timeout):
        return True  # every host has 8883 open

    def fake_cn(host, port, timeout):
        return "mosquitto.example.com"  # not a Bambu serial shape

    monkeypatch.setattr(db, "_tcp_open", fake_tcp_open)
    monkeypatch.setattr(db, "_cert_common_name", fake_cn)

    found = await db.discover_bambu_lan(subnets=[net], timeout_s=5.0)
    assert found == []


@pytest.mark.asyncio
async def test_discover_no_subnets_returns_empty(monkeypatch):
    found = await db.discover_bambu_lan(subnets=[], timeout_s=1.0)
    assert found == []


@pytest.mark.asyncio
async def test_discover_dedupes_by_serial(monkeypatch):
    # Two IPs that both present the same serial (e.g. dual NIC) collapse to one.
    net = ipaddress.ip_network("192.168.50.0/29")  # .1..-.6
    serial = "00M09D461802825"

    async def fake_tcp_open(host, port, timeout):
        return host in ("192.168.50.2", "192.168.50.3")

    def fake_cn(host, port, timeout):
        return serial

    monkeypatch.setattr(db, "_tcp_open", fake_tcp_open)
    monkeypatch.setattr(db, "_cert_common_name", fake_cn)

    found = await db.discover_bambu_lan(subnets=[net], timeout_s=5.0)
    assert len(found) == 1
    assert found[0].serial == serial
    assert found[0].name == "Bambu Lab X1 Carbon"


def test_discovered_printer_serial_roundtrips_to_dict():
    p = DiscoveredPrinter(
        service_name="bambu-X", service_type="_bambu-portscan._tcp",
        adapter="bambu_lan", name="Bambu Lab P1P", host="10.0.0.5",
        port=8883, serial="01S00X000000000",
        properties={"needs_access_code": True},
    )
    d = p.to_dict()
    assert d["serial"] == "01S00X000000000"
    assert d["properties"]["needs_access_code"] is True
