"""TelemetryBatcher — collects per-printer telemetry points and publishes the
most recent one per N-second window to MQTT.

Strategy: latest-wins (NOT average). For high-frequency adapters, this samples
down. For low-frequency (idle state, 0.2 Hz), it just relays as-is.
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Optional

from printerp_bridge.adapters.base import TelemetryPoint

log = logging.getLogger(__name__)


class TelemetryBatcher:
    def __init__(self, mqtt, topic: str, window_s: float = 5.0) -> None:
        self._mqtt = mqtt
        self._topic = topic
        self._window_s = window_s
        self._latest: Optional[TelemetryPoint] = None
        self._last_published_state: Optional[str] = None

    def enqueue(self, point: TelemetryPoint) -> None:
        """Called from the adapter's stream consumer ON THE EVENT LOOP THREAD.

        NOT thread-safe — must not be called from paho's network thread or other
        non-loop threads. Use loop.call_soon_threadsafe() to bridge if needed.
        """
        # Important state transitions (error, paused) get published immediately,
        # bypassing the window so they are never dropped by latest-wins sampling.
        if (
            self._last_published_state is not None
            and point.state != self._last_published_state
            and point.state in ("error", "paused")
        ):
            try:
                self._mqtt.publish(self._topic, json.dumps(point.to_dict()), qos=0)
                log.info(
                    "telemetry IMMEDIATE publish for state transition %s -> %s",
                    self._last_published_state, point.state,
                )
                self._last_published_state = point.state
            except Exception:
                log.exception("immediate publish failed")
        self._latest = point

    async def run(self) -> None:
        log.info("telemetry batcher starting topic=%s window=%.1fs", self._topic, self._window_s)
        try:
            while True:
                await asyncio.sleep(self._window_s)
                point = self._latest
                if point is None:
                    continue
                self._latest = None
                try:
                    self._mqtt.publish(self._topic, json.dumps(point.to_dict()), qos=0)
                    self._last_published_state = point.state
                except Exception:
                    log.exception("batcher publish failed (continuing)")
        except asyncio.CancelledError:
            log.info("batcher cancelled")
            raise
