"""Async periodic health beacon for the Bridge daemon."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime, timezone

log = logging.getLogger(__name__)

BRIDGE_VERSION = "0.5.1"


class Heartbeat:
    """Publishes a JSON health beacon to the configured MQTT topic every N seconds.

    Designed to be launched as an asyncio Task. Cancel the task to stop.
    Exceptions from mqtt.publish() are logged but don't kill the loop;
    asyncio.CancelledError is re-raised so the runner sees the cancel.
    """

    def __init__(self, mqtt, topic: str, interval_s: float = 30.0) -> None:
        self._mqtt = mqtt
        self._topic = topic
        self._interval_s = interval_s
        self._started_at = time.time()

    def build_payload(self) -> dict:
        return {
            "bridge_version": BRIDGE_VERSION,
            "uptime_s": int(time.time() - self._started_at),
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        }

    async def run(self) -> None:
        log.info(
            "heartbeat starting topic=%s interval=%.1fs", self._topic, self._interval_s
        )
        try:
            while True:
                try:
                    self._mqtt.publish(self._topic, json.dumps(self.build_payload()), qos=0)
                except Exception:
                    log.exception("heartbeat publish failed (continuing)")
                await asyncio.sleep(self._interval_s)
        except asyncio.CancelledError:
            log.info("heartbeat cancelled")
            raise
