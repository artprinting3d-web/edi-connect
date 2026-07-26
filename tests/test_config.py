import shutil

import pytest

from printerp_bridge import config as cfg


@pytest.fixture
def temp_config_dir(monkeypatch, tmp_path):
    """Isolate each test to a tmp config dir."""
    test_dir = tmp_path / "bridge_cfg"
    monkeypatch.setattr(cfg, "CONFIG_DIR", test_dir)
    monkeypatch.setattr(cfg, "CONFIG_PATH", test_dir / "config.toml")
    yield
    if test_dir.exists():
        shutil.rmtree(test_dir)


def test_machine_id_is_stable():
    a = cfg.get_machine_id()
    b = cfg.get_machine_id()
    assert a == b
    assert isinstance(a, str)
    assert len(a) > 0


def test_load_empty_returns_empty_dict(temp_config_dir):
    assert cfg.load() == {}


def test_is_paired_false_when_no_config(temp_config_dir):
    assert cfg.is_paired() is False


def test_get_pairing_none_when_no_config(temp_config_dir):
    assert cfg.get_pairing() is None


def test_set_pairing_persists_and_load_returns(temp_config_dir):
    claim = {
        "bridge_id": 7,
        "owner_user_id": 42,
        "mqtt_username": "bridge_a3f5deadbeef0000",
        "mqtt_password": "secretplaintext1234567890abcdef",
        "broker_host": "mqtt.edufacturing.com",
        "broker_port": 8883,
        "topic_prefix": "tenants/42/bridges/7",
    }
    cfg.set_pairing(claim)
    assert cfg.is_paired() is True

    p = cfg.get_pairing()
    assert p["bridge_id"] == 7
    assert p["owner_user_id"] == 42
    assert p["mqtt_username"] == "bridge_a3f5deadbeef0000"
    assert p["mqtt_password"] == "secretplaintext1234567890abcdef"
    assert p["broker_host"] == "mqtt.edufacturing.com"
    assert p["broker_port"] == 8883
    assert p["topic_prefix"] == "tenants/42/bridges/7"


def test_password_encrypted_on_disk_not_plaintext(temp_config_dir):
    claim = {
        "bridge_id": 1,
        "owner_user_id": 1,
        "mqtt_username": "bridge_x0000000000000000",
        "mqtt_password": "VERY_SECRET_TOKEN_QWERTY",
        "broker_host": "h",
        "broker_port": 8883,
        "topic_prefix": "t",
    }
    cfg.set_pairing(claim)
    raw = cfg.CONFIG_PATH.read_text(encoding="utf-8")
    assert "VERY_SECRET_TOKEN_QWERTY" not in raw, "plaintext password leaked to disk!"
    # mqtt_password key should still appear (as encrypted value)
    assert "mqtt_password" in raw


def test_reset_clears_config(temp_config_dir):
    claim = {
        "bridge_id": 1, "owner_user_id": 1,
        "mqtt_username": "u", "mqtt_password": "p",
        "broker_host": "h", "broker_port": 1, "topic_prefix": "t",
    }
    cfg.set_pairing(claim)
    assert cfg.is_paired()
    cfg.reset()
    assert cfg.is_paired() is False
    assert cfg.get_pairing() is None


def test_install_salt_generated_once_and_stable(temp_config_dir):
    claim = {
        "bridge_id": 1, "owner_user_id": 1,
        "mqtt_username": "u", "mqtt_password": "p1",
        "broker_host": "h", "broker_port": 1, "topic_prefix": "t",
    }
    cfg.set_pairing(claim)
    config_first = cfg.load()
    salt_first = config_first["bridge"]["install_salt"]
    assert len(salt_first) == 32  # 16 hex bytes

    # Second save should preserve salt
    claim2 = dict(claim, mqtt_password="p2")
    cfg.set_pairing(claim2)
    config_second = cfg.load()
    assert config_second["bridge"]["install_salt"] == salt_first


def test_reset_then_repair_generates_new_salt(temp_config_dir):
    claim = {
        "bridge_id": 1, "owner_user_id": 1,
        "mqtt_username": "u", "mqtt_password": "p",
        "broker_host": "h", "broker_port": 1, "topic_prefix": "t",
    }
    cfg.set_pairing(claim)
    salt1 = cfg.load()["bridge"]["install_salt"]
    cfg.reset()
    cfg.set_pairing(claim)
    salt2 = cfg.load()["bridge"]["install_salt"]
    assert salt1 != salt2
