"""Tests for PrinterRegistry — stored list of printers in local config."""
import shutil

import pytest

from printerp_bridge import config as cfg
from printerp_bridge import printers as printers_mod


@pytest.fixture
def temp_config_dir(monkeypatch, tmp_path):
    test_dir = tmp_path / "bridge_cfg"
    monkeypatch.setattr(cfg, "CONFIG_DIR", test_dir)
    monkeypatch.setattr(cfg, "CONFIG_PATH", test_dir / "config.toml")
    yield
    if test_dir.exists():
        shutil.rmtree(test_dir)


def test_list_printers_empty_initially(temp_config_dir):
    assert printers_mod.list_printers() == []


def test_add_printer_persists_and_list_returns(temp_config_dir):
    pid = printers_mod.add_printer(
        name="Voron 2.4",
        adapter="moonraker",
        host="192.168.1.50",
        port=7125,
    )
    assert pid  # returns the generated printer_id
    # ID must be numeric (matches PHP consumer regex /^\d+$/ + fits BIGINT UNSIGNED)
    assert pid.isdigit()
    assert len(pid) >= 14  # 53-bit number is up to 16 decimal digits
    plist = printers_mod.list_printers()
    assert len(plist) == 1
    assert plist[0]["id"] == pid
    assert plist[0]["name"] == "Voron 2.4"
    assert plist[0]["adapter"] == "moonraker"
    assert plist[0]["host"] == "192.168.1.50"
    assert plist[0]["port"] == 7125
    assert plist[0]["enabled"] is True
    assert "added_at" in plist[0]


def test_add_two_printers(temp_config_dir):
    p1 = printers_mod.add_printer(name="A", adapter="moonraker", host="h1", port=7125)
    p2 = printers_mod.add_printer(name="B", adapter="moonraker", host="h2", port=7125)
    assert p1 != p2
    assert len(printers_mod.list_printers()) == 2


def test_remove_printer_deletes_from_list(temp_config_dir):
    p1 = printers_mod.add_printer(name="A", adapter="moonraker", host="h1", port=7125)
    p2 = printers_mod.add_printer(name="B", adapter="moonraker", host="h2", port=7125)
    printers_mod.remove_printer(p1)
    remaining = printers_mod.list_printers()
    assert len(remaining) == 1
    assert remaining[0]["id"] == p2


def test_remove_unknown_printer_is_noop(temp_config_dir):
    printers_mod.add_printer(name="A", adapter="moonraker", host="h1", port=7125)
    printers_mod.remove_printer("does-not-exist")
    assert len(printers_mod.list_printers()) == 1


def test_get_printer_returns_dict_or_none(temp_config_dir):
    pid = printers_mod.add_printer(name="A", adapter="moonraker", host="h1", port=7125)
    p = printers_mod.get_printer(pid)
    assert p is not None
    assert p["id"] == pid
    assert printers_mod.get_printer("nope") is None


def test_add_printer_with_api_key_persists_it(temp_config_dir):
    pid = printers_mod.add_printer(
        name="A", adapter="moonraker", host="h1", port=7125, api_key="secret-token"
    )
    p = printers_mod.get_printer(pid)
    assert p["api_key"] == "secret-token"


def test_add_printer_validates_adapter_string(temp_config_dir):
    """Unknown adapter raises ValueError so misconfig fails fast."""
    with pytest.raises(ValueError, match="unknown adapter"):
        printers_mod.add_printer(name="A", adapter="brother-fax", host="h", port=80)


def test_add_printer_with_serial_number_persists_it(temp_config_dir):
    pid = printers_mod.add_printer(
        name="X1C", adapter="moonraker",  # moonraker is a supported adapter
        host="h", port=80, serial_number="ABC123XYZ",
    )
    p = printers_mod.get_printer(pid)
    assert p["serial_number"] == "ABC123XYZ"
