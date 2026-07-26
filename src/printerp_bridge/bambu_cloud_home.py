"""CLI: home a Bambu printer via the cloud channel (works around the LAN
G-code block). Requires a prior cloud login (bambu_cloud_login).

  python -m printerp_bridge.bambu_cloud_home [SERIAL]

Defaults to the P1P serial if none given.
"""
from __future__ import annotations

import asyncio
import sys

from printerp_bridge import bambu_cloud_auth as auth
from printerp_bridge.adapters.bambu_cloud import BambuCloudAdapter


async def _run(serial: str) -> int:
    if not auth.load_credentials():
        print("NOT LOGGED IN — run:  python -m printerp_bridge.bambu_cloud_login ...")
        return 1
    a = BambuCloudAdapter(printer_id="home-cli", name="home", serial_number=serial)
    try:
        await a.connect()
    except Exception as exc:
        print("cloud connect failed:", exc)
        return 2
    print("connected to Bambu cloud; sending HOME (G28)…")
    res = await a.home()
    print("home result:", res.ok, "-", res.detail)
    await asyncio.sleep(3)
    await a.disconnect()
    return 0 if res.ok else 3


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    serial = argv[0] if argv else "01S00X000000000"
    return asyncio.run(_run(serial))


if __name__ == "__main__":
    raise SystemExit(main())
