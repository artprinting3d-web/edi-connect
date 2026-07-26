"""Tests for BambuLanAdapter.upload_gcode — real FTPS upload (Phase 3-C Task 6).

Bambu LAN mode exposes an FTPS server (implicit TLS, port 990, user "bblp",
password = the printer's access code, self-signed cert). ftplib is mocked —
no real network access, no real printer.
"""
from __future__ import annotations

from unittest.mock import patch

from printerp_bridge.adapters.bambu_lan import BambuLanAdapter


def _adapter() -> BambuLanAdapter:
    return BambuLanAdapter(
        printer_id="1",
        name="P1P",
        host="192.168.1.9",
        api_key="12345678",
        serial_number="01S00X000000000",
    )


async def test_upload_gcode_ftps_flow(tmp_path):
    f = tmp_path / "job7.gcode.3mf"
    f.write_bytes(b"PK\x03\x04fake3mf")
    with patch("printerp_bridge.adapters.bambu_lan.ImplicitFTPTLS") as MockFtp:
        inst = MockFtp.return_value
        res = await _adapter().upload_gcode(str(f), "job7.gcode.3mf")
    assert res.ok, res.detail
    inst.connect.assert_called_once()
    args, kwargs = inst.connect.call_args
    assert ("192.168.1.9" in args or kwargs.get("host") == "192.168.1.9")
    assert (990 in args or kwargs.get("port") == 990)
    inst.login.assert_called_once_with("bblp", "12345678")
    inst.prot_p.assert_called_once()
    # P-series prints from /sdcard/cache/, so the upload lands there too.
    inst.cwd.assert_called_once_with("cache")
    (cmd, _fh), _ = inst.storbinary.call_args
    assert cmd == "STOR job7.gcode.3mf"
    # Teardown is close(), NOT quit(): Bambu never answers QUIT and never sends
    # close_notify, so quit() blocks forever after a completed STOR.
    # Verified on a real P1P (fw 01.09) 2026-07-20.
    inst.close.assert_called_once()
    inst.quit.assert_not_called()


async def test_upload_gcode_failure_is_result_not_raise(tmp_path):
    f = tmp_path / "x.3mf"
    f.write_bytes(b"x")
    with patch("printerp_bridge.adapters.bambu_lan.ImplicitFTPTLS") as MockFtp:
        MockFtp.return_value.login.side_effect = OSError("conn refused")
        res = await _adapter().upload_gcode(str(f), "x.3mf")
    assert res.ok is False and "ftps upload failed" in res.detail


async def test_upload_ok_even_if_close_fails(tmp_path):
    """A completed STOR must not be reported as a failure because the socket
    teardown threw — Bambu regularly drops the control connection rudely."""
    f = tmp_path / "ok.gcode.3mf"
    f.write_bytes(b"x")
    with patch("printerp_bridge.adapters.bambu_lan.ImplicitFTPTLS") as MockFtp:
        inst = MockFtp.return_value
        inst.close.side_effect = OSError("bye failed")
        res = await _adapter().upload_gcode(str(f), "ok.gcode.3mf")
    assert res.ok, res.detail          # storbinary мина → успехът се пази
    inst.close.assert_called_once()


async def test_raw_gcode_is_wrapped_into_bambu_3mf(tmp_path):
    """P-series firmware refuses raw gcode — upload must pack it into a .3mf
    and STOR it under the normalised <stem>.gcode.3mf name."""
    f = tmp_path / "raw.gcode"
    f.write_bytes(b"G28\nG1 X10 Y10\n")
    with patch("printerp_bridge.adapters.bambu_lan.ImplicitFTPTLS") as MockFtp:
        inst = MockFtp.return_value
        res = await _adapter().upload_gcode(str(f), "raw.gcode")
    assert res.ok, res.detail
    (cmd, fh), _ = inst.storbinary.call_args
    assert cmd == "STOR raw.gcode.3mf"
    assert fh.getvalue()[:2] == b"PK"   # a zip → the packer ran
