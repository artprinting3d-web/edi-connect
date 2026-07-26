"""paho-mqtt 2.x wrapper with TLS, auto-reconnect, and sync interface for the Bridge daemon."""
from __future__ import annotations

import logging
import ssl
from typing import Callable, Optional, Union

import paho.mqtt.client as mqtt

log = logging.getLogger(__name__)

_MAX_AUTH_FAILURES = 5


class BridgeMQTT:
    """Persistent MQTT/TLS connection. paho-mqtt runs a background network thread."""

    def __init__(
        self,
        host: str,
        port: int,
        username: str,
        password: str,
        client_id: str,
        on_connect: Optional[Callable[[], None]] = None,
        on_disconnect: Optional[Callable[[int], None]] = None,
        on_auth_failed: Optional[Callable[[], None]] = None,
        tls_context: Optional[ssl.SSLContext] = None,
        tls_insecure: bool = False,
    ) -> None:
        self.host = host
        self.port = port

        # paho-mqtt 2.x prefers CallbackAPIVersion.VERSION2; fall back gracefully
        if hasattr(mqtt, "CallbackAPIVersion"):
            self._client = mqtt.Client(
                client_id=client_id,
                callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            )
        else:
            self._client = mqtt.Client(client_id=client_id)

        self._client.username_pw_set(username, password)
        # Use provided context or system CA bundle (no deprecated PROTOCOL_TLSv1_2)
        if tls_context is None:
            tls_context = ssl.create_default_context()
        self._client.tls_set_context(tls_context)
        if tls_insecure:
            self._client.tls_insecure_set(True)
        else:
            self._client.tls_insecure_set(False)
        self._client.reconnect_delay_set(min_delay=1, max_delay=60)

        self._user_on_connect = on_connect
        self._user_on_disconnect = on_disconnect
        self._user_on_auth_failed = on_auth_failed
        self._client.on_connect = self._handle_connect
        self._client.on_disconnect = self._handle_disconnect

        self._connected = False
        self._auth_failures = 0
        # (topic_filter, qos) pairs — re-applied on every (re)connect. paho neither
        # queues a SUBSCRIBE issued before CONNACK (returns MQTT_ERR_NO_CONN and
        # silently drops it) nor restores subscriptions after a reconnect, so the
        # daemon would connect fine yet NEVER receive cmd/+ messages. The local
        # message_callback_add() registrations persist; only the broker-side
        # SUBSCRIBE must be re-sent — that happens in _handle_connect.
        self._subscriptions: list[tuple[str, int]] = []

    # --- paho callbacks (run from network thread) -----------------------------

    def _handle_connect(self, client, userdata, flags, rc, *args, **kwargs):
        if rc == 0:
            self._auth_failures = 0  # reset on successful connect
            self._connected = True
            log.info("MQTT connected to %s:%s", self.host, self.port)
            # Re-establish every subscription on each (re)connect — see __init__.
            # Done BEFORE user_on_connect so a start_job the broker queued while we
            # were down is delivered the moment the SUBSCRIBE lands.
            for topic_filter, qos in self._subscriptions:
                client.subscribe(topic_filter, qos=qos)
                log.info("MQTT (re)subscribed to %s (qos=%d)", topic_filter, qos)
            if self._user_on_connect:
                try:
                    self._user_on_connect()
                except Exception:
                    log.exception("user on_connect callback raised")
        elif rc in (4, 5):  # 4=bad credentials, 5=not authorized
            self._connected = False
            self._auth_failures += 1
            log.warning("MQTT auth failure #%d (rc=%d)", self._auth_failures, rc)
            if self._auth_failures >= _MAX_AUTH_FAILURES:
                log.error(
                    "MQTT auth failed %d times — giving up; user must re-pair",
                    self._auth_failures,
                )
                self._client.loop_stop()  # stop reconnect loop
                if self._user_on_auth_failed:
                    try:
                        self._user_on_auth_failed()
                    except Exception:
                        log.exception("on_auth_failed callback raised")
        else:
            self._connected = False
            log.warning("MQTT connect failed rc=%s", rc)

    def _handle_disconnect(self, client, userdata, *args, **kwargs):
        # Paho's signature varies by callback API version; rc may be in args
        rc = args[-1] if args else 0
        self._connected = False
        log.info("MQTT disconnected rc=%s", rc)
        if self._user_on_disconnect:
            try:
                self._user_on_disconnect(rc)
            except Exception:
                log.exception("user on_disconnect callback raised")

    # --- Public sync API ------------------------------------------------------

    def connect(self) -> None:
        self._client.connect_async(self.host, self.port, keepalive=60)
        self._client.loop_start()

    def disconnect(self) -> None:
        self._client.loop_stop()
        self._client.disconnect()
        self._connected = False

    def publish(
        self,
        topic: str,
        payload: Union[str, bytes],
        qos: int = 0,
        retain: bool = False,
    ) -> None:
        self._client.publish(topic, payload, qos=qos, retain=retain)

    def subscribe(
        self,
        topic_filter: str,
        callback: Callable[[str, bytes], None],
        qos: int = 0,
    ) -> None:
        def _adapter(client, userdata, message):
            try:
                callback(message.topic, message.payload)
            except Exception:
                log.exception("subscribe callback raised for %s", message.topic)

        self._client.message_callback_add(topic_filter, _adapter)
        # Record for (re)subscription on connect; subscribe now only if already up.
        # A call before CONNACK would be dropped by paho, so defer to _handle_connect.
        self._subscriptions.append((topic_filter, qos))
        if self._connected:
            self._client.subscribe(topic_filter, qos=qos)

    @property
    def is_connected(self) -> bool:
        return self._connected
