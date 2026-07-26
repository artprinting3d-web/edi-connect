#!/usr/bin/env bash
# PrintERP Bridge — Linux uninstall
# Stops + disables service, removes binary + unit. Preserves user's ~/.printerp-bridge/.
set -euo pipefail

if [ "$EUID" -ne 0 ]; then
    echo "ERROR: run as root: sudo ./uninstall.sh"
    exit 1
fi

if systemctl list-unit-files | grep -q '^printerp-bridge.service'; then
    systemctl stop printerp-bridge.service || true
    systemctl disable printerp-bridge.service || true
fi

rm -f /usr/local/bin/printerp-bridge
rm -f /etc/systemd/system/printerp-bridge.service
systemctl daemon-reload

echo ""
echo "PrintERP Bridge uninstalled."
echo "Pairing config preserved at ~/.printerp-bridge/  (delete manually if desired)."
