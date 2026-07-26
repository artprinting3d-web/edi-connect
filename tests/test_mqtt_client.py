from unittest.mock import MagicMock, patch

from printerp_bridge.mqtt_client import BridgeMQTT


def _patch_paho():
    """Returns (MockClient class, MagicMock instance) so each test can configure behavior."""
    patcher = patch("printerp_bridge.mqtt_client.mqtt.Client")
    MockClient = patcher.start()
    instance = MagicMock()
    MockClient.return_value = instance
    return patcher, MockClient, instance


def test_init_configures_paho_with_tls_and_auth():
    patcher, MockClient, inst = _patch_paho()
    try:
        b = BridgeMQTT(
            host="mqtt.edufacturing.com", port=8883,
            username="bridge_x", password="secret",
            client_id="printerp-bridge-xyz",
        )

        MockClient.assert_called_once()
        inst.username_pw_set.assert_called_once_with("bridge_x", "secret")
        inst.tls_set_context.assert_called_once()
        # TLS hostname verification must remain ENABLED (no tls_insecure_set(True))
        inst.tls_insecure_set.assert_called_once_with(False)
        # Auto-reconnect with exponential backoff
        inst.reconnect_delay_set.assert_called_once_with(min_delay=1, max_delay=60)
        assert b.is_connected is False
    finally:
        patcher.stop()


def test_connect_calls_paho_connect_async_and_loop_start():
    patcher, _, inst = _patch_paho()
    try:
        b = BridgeMQTT("h", 8883, "u", "p", "cid")
        b.connect()
        inst.connect_async.assert_called_once_with("h", 8883, keepalive=60)
        inst.loop_start.assert_called_once()
    finally:
        patcher.stop()


def test_publish_calls_paho_publish_with_qos_and_retain():
    patcher, _, inst = _patch_paho()
    try:
        b = BridgeMQTT("h", 8883, "u", "p", "cid")
        b.publish("topic/x", '{"a":1}', qos=1, retain=True)
        inst.publish.assert_called_once_with("topic/x", '{"a":1}', qos=1, retain=True)
    finally:
        patcher.stop()


def test_publish_defaults_qos0_no_retain():
    patcher, _, inst = _patch_paho()
    try:
        b = BridgeMQTT("h", 8883, "u", "p", "cid")
        b.publish("t", "p")
        inst.publish.assert_called_once_with("t", "p", qos=0, retain=False)
    finally:
        patcher.stop()


def test_subscribe_before_connack_defers_broker_subscribe():
    """paho drops a SUBSCRIBE issued before CONNACK (MQTT_ERR_NO_CONN, silently).

    So subscribe() registers the local callback immediately but must NOT hit the
    broker yet — that happens in _handle_connect. Regression guard for the bug
    where the daemon reported "connected" and never received a single command.
    """
    patcher, _, inst = _patch_paho()
    try:
        b = BridgeMQTT("h", 8883, "u", "p", "cid")
        cb = MagicMock()
        b.subscribe("topic/+", cb, qos=1)

        inst.subscribe.assert_not_called()
        inst.message_callback_add.assert_called_once()
        add_args, _ = inst.message_callback_add.call_args
        assert add_args[0] == "topic/+"
    finally:
        patcher.stop()


def test_subscribe_while_connected_hits_broker_immediately():
    patcher, _, inst = _patch_paho()
    try:
        b = BridgeMQTT("h", 8883, "u", "p", "cid")
        b._handle_connect(inst, None, {}, 0)          # CONNACK, rc=0
        inst.subscribe.reset_mock()

        b.subscribe("late/topic", MagicMock(), qos=1)
        inst.subscribe.assert_called_once_with("late/topic", qos=1)
    finally:
        patcher.stop()


def test_subscriptions_are_reapplied_on_every_connect():
    """Reconnect must re-SUBSCRIBE: paho restores neither queued nor prior subs."""
    patcher, _, inst = _patch_paho()
    try:
        b = BridgeMQTT("h", 8883, "u", "p", "cid")
        b.subscribe("cmd/+", MagicMock(), qos=1)
        b.subscribe("other/#", MagicMock(), qos=0)

        b._handle_connect(inst, None, {}, 0)
        assert inst.subscribe.call_args_list == [
            (("cmd/+",), {"qos": 1}),
            (("other/#",), {"qos": 0}),
        ]

        # Drop and come back — both must be re-sent.
        inst.subscribe.reset_mock()
        b._handle_disconnect(inst, None, 1)
        assert b.is_connected is False
        b._handle_connect(inst, None, {}, 0)
        assert inst.subscribe.call_args_list == [
            (("cmd/+",), {"qos": 1}),
            (("other/#",), {"qos": 0}),
        ]
    finally:
        patcher.stop()


def test_subscribe_happens_before_user_on_connect_callback():
    """A start_job the broker queued while we were down must land the moment the
    SUBSCRIBE does — so SUBSCRIBE has to precede the user's on_connect hook."""
    patcher, MockClient, inst = _patch_paho()
    try:
        order: list[str] = []
        inst.subscribe.side_effect = lambda *a, **k: order.append("subscribe")
        b = BridgeMQTT(
            "h", 8883, "u", "p", "cid",
            on_connect=lambda: order.append("on_connect"),
        )
        b.subscribe("cmd/+", MagicMock(), qos=1)
        b._handle_connect(inst, None, {}, 0)
        assert order == ["subscribe", "on_connect"]
    finally:
        patcher.stop()


def test_subscribe_callback_receives_topic_and_payload():
    patcher, _, inst = _patch_paho()
    try:
        b = BridgeMQTT("h", 8883, "u", "p", "cid")
        cb = MagicMock()
        b.subscribe("t", cb)
        # Extract the adapter that BridgeMQTT registered with paho
        _, registered_adapter = inst.message_callback_add.call_args.args

        fake_msg = MagicMock()
        fake_msg.topic = "actual/topic"
        fake_msg.payload = b'{"x":1}'
        registered_adapter(MagicMock(), None, fake_msg)
        cb.assert_called_once_with("actual/topic", b'{"x":1}')
    finally:
        patcher.stop()


def test_subscribe_callback_exception_does_not_propagate():
    patcher, _, inst = _patch_paho()
    try:
        b = BridgeMQTT("h", 8883, "u", "p", "cid")
        cb = MagicMock(side_effect=RuntimeError("boom"))
        b.subscribe("t", cb)
        _, adapter = inst.message_callback_add.call_args.args
        fake_msg = MagicMock(topic="t", payload=b'')
        # Must not raise — paho would otherwise lose the network thread.
        adapter(MagicMock(), None, fake_msg)
    finally:
        patcher.stop()


def test_disconnect_stops_loop_and_disconnects():
    patcher, _, inst = _patch_paho()
    try:
        b = BridgeMQTT("h", 8883, "u", "p", "cid")
        b.disconnect()
        inst.loop_stop.assert_called_once()
        inst.disconnect.assert_called_once()
        assert b.is_connected is False
    finally:
        patcher.stop()


def test_on_connect_user_callback_fires_on_rc0():
    patcher, _, inst = _patch_paho()
    try:
        user_cb = MagicMock()
        b = BridgeMQTT("h", 8883, "u", "p", "cid", on_connect=user_cb)

        # The wrapper assigns inst.on_connect = self._handle_connect
        # Call that handler directly with rc=0 to simulate a successful connect.
        handler = inst.on_connect
        handler(inst, None, {}, 0)

        assert b.is_connected is True
        user_cb.assert_called_once()
    finally:
        patcher.stop()


def test_on_connect_user_callback_NOT_fired_on_failure():
    patcher, _, inst = _patch_paho()
    try:
        user_cb = MagicMock()
        b = BridgeMQTT("h", 8883, "u", "p", "cid", on_connect=user_cb)
        handler = inst.on_connect
        handler(inst, None, {}, 5)  # rc=5 = auth failure
        assert b.is_connected is False
        user_cb.assert_not_called()
    finally:
        patcher.stop()


def test_on_disconnect_user_callback_invoked():
    patcher, _, inst = _patch_paho()
    try:
        user_cb = MagicMock()
        b = BridgeMQTT("h", 8883, "u", "p", "cid", on_disconnect=user_cb)
        # Simulate rc=0 connect first
        inst.on_connect(inst, None, {}, 0)
        assert b.is_connected is True
        # Now simulate disconnect
        inst.on_disconnect(inst, None, 0)
        assert b.is_connected is False
        user_cb.assert_called_once()
    finally:
        patcher.stop()


def test_5_consecutive_auth_failures_triggers_callback():
    patcher, _, inst = _patch_paho()
    try:
        cb = MagicMock()
        b = BridgeMQTT("h", 8883, "u", "p", "cid", on_auth_failed=cb)
        for _ in range(5):
            inst.on_connect(inst, None, {}, 5)
        cb.assert_called_once()
        inst.loop_stop.assert_called()
    finally:
        patcher.stop()


def test_custom_tls_context_used_when_provided():
    patcher, _, inst = _patch_paho()
    try:
        import ssl
        ctx = ssl.create_default_context()
        b = BridgeMQTT("h", 8883, "u", "p", "cid", tls_context=ctx)
        inst.tls_set_context.assert_called_once_with(ctx)
    finally:
        patcher.stop()


def test_tls_insecure_flag_calls_insecure_set_true():
    patcher, _, inst = _patch_paho()
    try:
        b = BridgeMQTT("h", 8883, "u", "p", "cid", tls_insecure=True)
        inst.tls_insecure_set.assert_called_once_with(True)
    finally:
        patcher.stop()
