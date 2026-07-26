from unittest.mock import MagicMock, patch

import pytest

from printerp_bridge import pairing


def _mock_response(status: int, json_data: dict | None = None, text: str = ""):
    m = MagicMock()
    m.status_code = status
    m.json.return_value = json_data or {}
    m.text = text
    return m


def test_claim_success_returns_response_dict():
    expected = {
        "bridge_id": 7,
        "mqtt_username": "bridge_abcdef0123456789",
        "mqtt_password": "32hexcharsforpassword0000000",
        "broker_host": "mqtt.edufacturing.com",
        "broker_port": 8883,
        "broker_use_tls": True,
        "owner_user_id": 42,
        "topic_prefix": "tenants/42/bridges/7",
    }
    with patch("printerp_bridge.pairing.requests.post") as post:
        post.return_value = _mock_response(200, expected)
        result = pairing.claim("123456", "machine-x", "linux")

    assert result["bridge_id"] == 7
    assert result["mqtt_username"] == "bridge_abcdef0123456789"
    assert result["broker_host"] == "mqtt.edufacturing.com"


def test_claim_sends_correct_request_body():
    with patch("printerp_bridge.pairing.requests.post") as post:
        post.return_value = _mock_response(200, {
            "bridge_id": 1, "mqtt_username": "bridge_x", "mqtt_password": "p",
            "broker_host": "h", "broker_port": 8883, "broker_use_tls": True,
            "owner_user_id": 1, "topic_prefix": "t",
        })
        pairing.claim(
            "654321", "my-machine-id", "windows",
            bridge_version="0.5.0",
            api_root="https://staging.example.com/wp-json/edufacturing/v1",
        )

    args, kwargs = post.call_args
    assert args[0] == "https://staging.example.com/wp-json/edufacturing/v1/printerp/bridges/claim"
    body = kwargs["json"]
    assert body["code"] == "654321"
    assert body["machine_id"] == "my-machine-id"
    assert body["os_type"] == "windows"
    assert body["bridge_version"] == "0.5.0"
    assert kwargs["timeout"] == 15.0
    assert kwargs["headers"]["User-Agent"] == "printerp-bridge/0.5.0"


def test_claim_api_root_trailing_slash_handled():
    with patch("printerp_bridge.pairing.requests.post") as post:
        post.return_value = _mock_response(200, {
            "bridge_id": 1, "mqtt_username": "u", "mqtt_password": "p",
            "broker_host": "h", "broker_port": 1, "broker_use_tls": True,
            "owner_user_id": 1, "topic_prefix": "t",
        })
        pairing.claim("123456", "m", "linux", api_root="https://x.test/wp-json/edufacturing/v1/")

    args, _ = post.call_args
    assert args[0] == "https://x.test/wp-json/edufacturing/v1/printerp/bridges/claim"


def test_claim_404_raises_code_invalid():
    with patch("printerp_bridge.pairing.requests.post") as post:
        post.return_value = _mock_response(404, {"message": "unknown"})
        with pytest.raises(pairing.CodeInvalid):
            pairing.claim("000000", "m", "linux")


def test_claim_409_raises_code_consumed():
    with patch("printerp_bridge.pairing.requests.post") as post:
        post.return_value = _mock_response(409, {"message": "consumed"})
        with pytest.raises(pairing.CodeConsumed):
            pairing.claim("123456", "m", "linux")


def test_claim_410_raises_code_expired():
    with patch("printerp_bridge.pairing.requests.post") as post:
        post.return_value = _mock_response(410, {"message": "expired"})
        with pytest.raises(pairing.CodeExpired):
            pairing.claim("123456", "m", "linux")


def test_claim_429_raises_rate_limited():
    with patch("printerp_bridge.pairing.requests.post") as post:
        post.return_value = _mock_response(429, {"message": "rate limited"})
        with pytest.raises(pairing.RateLimited):
            pairing.claim("123456", "m", "linux")


def test_claim_500_raises_generic_pairing_error():
    with patch("printerp_bridge.pairing.requests.post") as post:
        post.return_value = _mock_response(500, text="Internal server error")
        with pytest.raises(pairing.PairingError):
            pairing.claim("123456", "m", "linux")


def test_all_custom_exceptions_subclass_pairing_error():
    """Caller can catch PairingError as the catch-all."""
    assert issubclass(pairing.CodeInvalid, pairing.PairingError)
    assert issubclass(pairing.CodeConsumed, pairing.PairingError)
    assert issubclass(pairing.CodeExpired, pairing.PairingError)
    assert issubclass(pairing.RateLimited, pairing.PairingError)
