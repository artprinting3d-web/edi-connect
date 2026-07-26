"""Entry point: python -m printerp_bridge"""
from __future__ import annotations

import asyncio
import logging

from printerp_bridge.main import run_bridge, shutdown_sync

log = logging.getLogger(__name__)


def run() -> None:
    try:
        asyncio.run(run_bridge())
    except KeyboardInterrupt:
        log.info("interrupted via KeyboardInterrupt — running sync cleanup")
    finally:
        shutdown_sync()


if __name__ == "__main__":
    run()
