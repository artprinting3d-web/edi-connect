"""Bambu P/A-series LAN camera relay — the "local liveview" protocol (TCP 6000).

The P1P/A1 have NO RTSP server (that is X1-only). They serve a proprietary
TLS binary stream on port 6000: an 80-byte auth packet (a fixed 16-byte magic
header + username + access-code, each padded to 32 bytes), then a sequence of
frames — each a 16-byte header whose first LE uint32 is the JPEG payload size,
followed by that many bytes of a JPEG image (SOI ff d8 … EOI ff d9).

OrcaSlicer ships no open decoder for this (Bambu's is the closed-source
BambuSource.dll), so this reimplements the community-documented wire format.
It exists so the bridge can pull frames the browser can't (no browser API can
open an authenticated raw TLS socket + parse a custom frame format) and re-serve
them as an MJPEG stream an <img> tag consumes trivially.

Verified handshake/framing must be confirmed against the real printer — see
web.py's /api/printers/{id}/camera.mjpeg route which drives this.
"""
from __future__ import annotations

import logging
import socket
import ssl
import struct
from typing import Iterator

log = logging.getLogger(__name__)

# 16-byte fixed prefix of the auth packet: four LE uint32 = (0x40, 0x3000, 0, 0).
# 0x3000 is the second word — must be encoded little-endian (b"\x00\x30\x00\x00"),
# not a lone 0x30 byte.
_AUTH_MAGIC = struct.pack("<IIII", 0x40, 0x3000, 0, 0)
_MAX_FRAME = 8_000_000  # sanity cap — a desynced size field must not allocate GBs


def _pad32(s: str) -> bytes:
    b = s.encode("ascii")[:32]
    return b + b"\x00" * (32 - len(b))


def _auth_packet(access_code: str, username: str = "bblp") -> bytes:
    return _AUTH_MAGIC + _pad32(username) + _pad32(access_code)


def jpeg_frames(
    host: str, access_code: str, port: int = 6000, timeout: float = 10.0
) -> Iterator[bytes]:
    """Yield JPEG frame bytes from the printer's port-6000 liveview stream.

    Blocking generator — call from a worker thread. Raises on connect/auth
    failure; yields nothing and returns cleanly when the stream ends or a frame
    desyncs (rather than reading garbage)."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE  # printer self-signed cert (same as MQTT/FTPS)
    raw = socket.create_connection((host, port), timeout=timeout)
    sock = ctx.wrap_socket(raw, server_hostname=host)
    sock.settimeout(timeout)
    try:
        sock.sendall(_auth_packet(access_code))
        buf = b""
        while True:
            while len(buf) < 16:
                chunk = sock.recv(4096)
                if not chunk:
                    return
                buf += chunk
            header, buf = buf[:16], buf[16:]
            size = struct.unpack("<I", header[:4])[0]
            if size <= 0 or size > _MAX_FRAME:
                log.warning("camera[%s] bad frame size %d — bailing", host, size)
                return
            while len(buf) < size:
                chunk = sock.recv(65536)
                if not chunk:
                    return
                buf += chunk
            frame, buf = buf[:size], buf[size:]
            if frame[:2] == b"\xff\xd8":  # valid JPEG SOI
                yield frame
    finally:
        try:
            sock.close()
        except Exception:  # noqa: BLE001
            pass


def probe(host: str, access_code: str, port: int = 6000, timeout: float = 8.0) -> dict:
    """One-shot diagnostic: connect, auth, try to read a single frame. Returns a
    dict describing what happened (for CLI/testing without a full relay)."""
    try:
        for frame in jpeg_frames(host, access_code, port, timeout):
            return {"ok": True, "first_frame_bytes": len(frame),
                    "jpeg_soi": frame[:2].hex(), "jpeg_eoi": frame[-2:].hex()}
        return {"ok": False, "detail": "stream ended before a valid JPEG frame"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "detail": f"{type(exc).__name__}: {exc}"}
