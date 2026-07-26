"""CLI: log into Bambu Cloud and store the token so BambuCloudAdapter can home.

Usage (args or env EF_BAMBU_ACCOUNT / EF_BAMBU_PASSWORD / EF_BAMBU_CODE / EF_BAMBU_REGION):

  # step 1 — password login (Bambu usually then emails a 6-digit code)
  python -m printerp_bridge.bambu_cloud_login --account you@mail.com --password 'secret'

  # step 2 — re-run with the emailed code
  python -m printerp_bridge.bambu_cloud_login --account you@mail.com --code 123456

The password is used once to trigger the code and is never stored; only the
resulting access token + uid are saved (encrypted) in the bridge config.
"""
from __future__ import annotations

import argparse
import os
import sys

from printerp_bridge import bambu_cloud_auth as auth


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="bambu_cloud_login")
    ap.add_argument("--account", default=os.environ.get("EF_BAMBU_ACCOUNT", ""))
    ap.add_argument("--password", default=os.environ.get("EF_BAMBU_PASSWORD", ""))
    ap.add_argument("--code", default=os.environ.get("EF_BAMBU_CODE", ""))
    ap.add_argument("--region", default=os.environ.get("EF_BAMBU_REGION", "us"))
    args = ap.parse_args(argv)

    if not args.account:
        print("ERROR: --account (Bambu email) is required", file=sys.stderr)
        return 2
    if not args.password and not args.code:
        print("ERROR: provide --password (first step) or --code (second step)", file=sys.stderr)
        return 2

    res = auth.complete_login_and_store(
        account=args.account,
        password=args.password or None,
        code=args.code or None,
        region=args.region,
    )
    status = res.get("status")

    if status == "need_code":
        print("A verification code was emailed to", args.account)
        print("Re-run with:  --account", args.account, "--code <the 6-digit code>")
        return 10
    if status == "tfa_required":
        print("This account has 2FA enabled — cloud login is not automated.")
        print("Use LAN mode / Bambu Studio, or disable 2FA to use cloud control.")
        return 11
    if status != "ok":
        print("LOGIN FAILED:", res.get("detail"), file=sys.stderr)
        return 1

    print("LOGIN OK — cloud credentials stored.")
    print("cloud username:", res.get("username"))
    devs = res.get("devices") or []
    print(f"bound devices ({len(devs)}):")
    for d in devs:
        print(f"  - {d.get('name')}  [{d.get('model')}]  serial={d.get('dev_id')}")
    print("\nNext: set the printer's adapter to 'bambu_cloud' and it can home.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
