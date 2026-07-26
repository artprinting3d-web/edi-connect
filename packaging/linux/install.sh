#!/usr/bin/env bash
# PrintERP Bridge — Linux install
# Requires: root (sudo) for systemd registration.
# Bundle layout expected:
#   ./printerp-bridge            (binary)
#   ./install.sh                 (this script)
#   ./printerp-bridge.service    (systemd unit template)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ "$EUID" -ne 0 ]; then
    echo "ERROR: run as root: sudo ./install.sh"
    exit 1
fi

# Find the user who'll own the daemon (sudo SUDO_USER, else fail)
INSTALL_USER="${SUDO_USER:-}"
if [ -z "$INSTALL_USER" ] || [ "$INSTALL_USER" = "root" ]; then
    echo "ERROR: could not detect invoking user. Run via 'sudo' as a non-root user:"
    echo "  sudo ./install.sh"
    exit 1
fi

BIN_SRC="$SCRIPT_DIR/printerp-bridge"
UNIT_SRC="$SCRIPT_DIR/printerp-bridge.service"
BIN_DST="/usr/local/bin/printerp-bridge"
UNIT_DST="/etc/systemd/system/printerp-bridge.service"

if [ ! -f "$BIN_SRC" ]; then
    echo "ERROR: $BIN_SRC not found in this directory."
    exit 1
fi
if [ ! -f "$UNIT_SRC" ]; then
    echo "ERROR: $UNIT_SRC not found in this directory."
    exit 1
fi

# Stop existing service if present (idempotent install)
if systemctl list-unit-files | grep -q '^printerp-bridge.service'; then
    echo "Stopping existing printerp-bridge.service..."
    systemctl stop printerp-bridge.service || true
fi

echo "Installing binary to $BIN_DST"
install -m 755 -o root -g root "$BIN_SRC" "$BIN_DST"

echo "Installing systemd unit (user=$INSTALL_USER)"
sed "s|__INSTALL_USER__|$INSTALL_USER|g" "$UNIT_SRC" > "$UNIT_DST"
chmod 644 "$UNIT_DST"

echo "Reloading systemd, enabling + starting service"
systemctl daemon-reload
systemctl enable --now printerp-bridge.service
sleep 2
systemctl --no-pager status printerp-bridge.service | head -10

cat <<EOF

============================================
 PrintERP Bridge installed successfully.

 Service:  printerp-bridge.service
 Status:   systemctl status printerp-bridge
 Logs:     journalctl -u printerp-bridge -f
 Restart:  sudo systemctl restart printerp-bridge

 Next step:
   Open http://localhost:7770 (or http://<this-host>:7770 from a browser
   on the same LAN) and enter the 6-digit pairing code from PrintERP UI.
============================================

EOF
