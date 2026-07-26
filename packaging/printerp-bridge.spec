# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for printerp-bridge.

Builds a single binary with embedded templates/pair.html.
Run from repo root:
    pyinstaller packaging/printerp-bridge.spec
Produces: dist/printerp-bridge (Linux) or dist/printerp-bridge.exe (Windows)
"""
from pathlib import Path

block_cipher = None

REPO_ROOT = Path(SPECPATH).parent
SRC = REPO_ROOT / "src" / "printerp_bridge"

# Bundle the bridge.edufacturing.com HTTPS cert (Plex-style) INTO the binary so a
# fresh user's EDi Connect serves https on 7771 with zero setup (camera/SD from
# the hosted slicer). Only bundled if present locally (the official build box) —
# the public source repo must NOT ship the key; a plain build simply omits it and
# HTTPS is disabled until a cert is dropped in ~/.printerp-bridge/certs/.
_CERT_DIR = Path.home() / ".printerp-bridge" / "certs"
_cert_datas = []
if (_CERT_DIR / "bridge-fullchain.pem").exists() and (_CERT_DIR / "bridge-privkey.pem").exists():
    _cert_datas = [
        (str(_CERT_DIR / "bridge-fullchain.pem"), "certs"),
        (str(_CERT_DIR / "bridge-privkey.pem"), "certs"),
    ]

a = Analysis(
    [str(SRC / "__main__.py")],
    pathex=[str(REPO_ROOT / "src")],
    binaries=[],
    datas=[
        (str(SRC / "templates" / "pair.html"), "printerp_bridge/templates"),
        (str(SRC / "templates" / "printers.html"), "printerp_bridge/templates"),
    ] + _cert_datas,
    hiddenimports=[
        "aiohttp.worker",
        "aiohttp.web_runner",
        "paho.mqtt.client",
        "cryptography.hazmat.backends.openssl.backend",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "test",
        "unittest",
        "pydoc",
        "doctest",
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="printerp-bridge",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
