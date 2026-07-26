# Install PrintERP Bridge

The Bridge is a small daemon that runs on a computer in the same network as your 3D printers. It receives commands from PrintERP cloud and relays them to printers via their native protocols (Klipper/Moonraker, PrusaLink, OctoPrint, Bambu LAN).

## Download

Get the latest installer for your OS from [GitHub Releases](https://github.com/artprinting3d-web/printerp-bridge/releases).

- **Windows 10/11 (64-bit):** `printerp-bridge-vX.Y.Z-windows-x64.zip`
- **Linux x86_64:** `printerp-bridge-vX.Y.Z-linux-x64.tar.gz`
- **Raspberry Pi (ARM64):** Not yet available in vX.Y.Z; coming in v0.3.

## Install

### Windows
1. Right-click the ZIP → Extract All → choose any folder (Desktop is fine).
2. Right-click `install.bat` → **Run as administrator**.
3. Browser opens automatically to http://127.0.0.1:7770.
4. Enter the 6-digit pairing code from PrintERP web UI → click Pair.

Full guide: see `README.txt` inside the ZIP.

### Linux
```bash
tar -xzf printerp-bridge-vX.Y.Z-linux-x64.tar.gz
cd printerp-bridge-vX.Y.Z
sudo ./install.sh
```

Then open `http://localhost:7770` in a browser. Enter pairing code → done.

Full guide: see `README.md` inside the tar.gz.

## What the Bridge does

- Runs as a system service (Windows Service / systemd unit) — autostart on boot.
- Holds a persistent MQTT/TLS connection to `mqtt.edufacturing.com:8883`.
- Publishes a heartbeat every 30 seconds so the PrintERP UI knows the bridge is online.
- In future versions (Phase 1c+): discovers your printers via mDNS, relays G-code dispatch from cloud → printer, and streams telemetry back.

## Where the Bridge stores its state

| Location | What |
|---|---|
| Windows | `%USERPROFILE%\.printerp-bridge\config.toml` |
| Linux | `~/.printerp-bridge/config.toml` (owned by the user who ran `sudo ./install.sh`) |

The MQTT password is encrypted with a key derived from the machine's stable ID. Copying the config file to a different machine WILL NOT WORK — you must re-pair.

## Uninstall

- Windows: right-click `uninstall.bat` → Run as administrator
- Linux: `sudo ./uninstall.sh`

Both leave your pairing state intact (in `~/.printerp-bridge/`). Delete that folder manually for a full clean uninstall.

## Security

- The pairing page (`http://127.0.0.1:7770`) listens ONLY on loopback — not exposed to your LAN.
- Cross-origin requests are blocked (no drive-by pairing from a malicious website).
- MQTT password stored encrypted at rest (Fernet, key derived from your machine ID + per-install random salt).
- All cloud traffic is over TLS 1.3.
