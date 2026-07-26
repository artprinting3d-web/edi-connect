#!/usr/bin/env bash
# Cross-build Linux x86_64 binary from any platform with Docker.
# Output: dist-linux/printerp-bridge (Linux ELF, ~25-40 MB)
#
# Uses python:3.11-slim-bullseye (glibc 2.31) for broad compat with LTS distros
# (Ubuntu 20.04+, Debian 11+, RHEL 9+, Raspberry Pi OS 64-bit).
#
# Two things this script is careful about:
#   1. It writes to dist-linux/ + build-linux/, NEVER to dist/ — dist/ holds the
#      Windows .exe that is currently published to your release directory.
#      An earlier version ran `rm -rf build dist` inside the container over a
#      bind-mount of the repo, which deleted that published artifact on the host.
#   2. It mounts ~/.printerp-bridge/certs into the container's HOME so the spec
#      bundles the bridge.edufacturing.com HTTPS cert (same as the Windows build).
#      Without it the Linux agent ships with no cert → no https on 7771 → camera
#      and SD browsing are dead for Linux users on the hosted slicer.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

IMAGE="python:3.11-slim-bullseye"
CERT_DIR="${BRIDGE_CERT_DIR:-$HOME/.printerp-bridge/certs}"

CERT_MOUNT=()
if [ -f "$CERT_DIR/bridge-fullchain.pem" ] && [ -f "$CERT_DIR/bridge-privkey.pem" ]; then
    echo "→ Bundling HTTPS cert from $CERT_DIR"
    CERT_MOUNT=(-v "$CERT_DIR":/root/.printerp-bridge/certs:ro)
else
    echo "⚠ No cert at $CERT_DIR — Linux binary will ship WITHOUT https (7771 disabled)."
    echo "  Set BRIDGE_CERT_DIR or copy bridge-{fullchain,privkey}.pem there first."
fi

echo "→ Pulling $IMAGE"
docker pull "$IMAGE"

echo "→ Building Linux binary in $IMAGE container"
docker run --rm \
    -v "$REPO_ROOT":/work \
    "${CERT_MOUNT[@]}" \
    -w /work \
    "$IMAGE" \
    bash -c '
        set -euo pipefail
        apt-get update -qq >/dev/null
        apt-get install -y -qq --no-install-recommends build-essential >/dev/null
        pip install --quiet --no-cache-dir -e ".[dev]"
        # -y overwrites the previous output in place; no deletion of dist/.
        pyinstaller -y \
            --distpath dist-linux \
            --workpath build-linux \
            packaging/printerp-bridge.spec 2>&1 | tail -5
        echo ""
        echo "=== Build output ==="
        ls -lh dist-linux/printerp-bridge
        file dist-linux/printerp-bridge
        python - <<"PY"
from PyInstaller.archive.readers import CArchiveReader
toc = CArchiveReader("dist-linux/printerp-bridge").toc
certs = [n for n in toc if n.startswith("certs/")]
print("bundled cert entries:", certs or "NONE (https on 7771 will be disabled)")
PY
    '

echo ""
echo "→ Done. Linux binary at: dist-linux/printerp-bridge"
ls -lh dist-linux/printerp-bridge
sha256sum dist-linux/printerp-bridge 2>/dev/null || true
file dist-linux/printerp-bridge 2>/dev/null || echo "(file command unavailable on host)"
