"""Config defaults + validation."""
from __future__ import annotations

import pytest

from bytedance_asr import config

REQUIRED = """\
[credentials]
api_key = "key"
access_key_id = "AKLT-x"
secret_access_key = "sk"
"""


def _write(tmp_path, monkeypatch, body):
    p = tmp_path / "config.toml"
    p.write_text(body, encoding="utf-8")
    monkeypatch.setattr(config, "CONFIG_PATH", p)
    return p


def test_defaults_when_optional_fields_missing(tmp_path, monkeypatch):
    body = REQUIRED + """
[tos]
bucket = "bkt"
region = "cn-hongkong"
"""
    _write(tmp_path, monkeypatch, body)
    cfg = config.load()
    assert cfg.tos_key_prefix == ""
    assert cfg.gc_enabled is True
    assert cfg.cny_per_hour == 0.8


def test_overrides_picked_up(tmp_path, monkeypatch):
    body = REQUIRED + """
[tos]
bucket = "bkt"
region = "cn-hongkong"
key_prefix = "asr-tmp"

[gc]
enabled = false

[pricing]
cny_per_hour = 1.25
"""
    _write(tmp_path, monkeypatch, body)
    cfg = config.load()
    assert cfg.tos_key_prefix == "asr-tmp"
    assert cfg.gc_enabled is False
    assert cfg.cny_per_hour == 1.25


def test_invalid_key_prefix_rejected(tmp_path, monkeypatch):
    body = REQUIRED + """
[tos]
bucket = "bkt"
region = "cn-hongkong"
key_prefix = "../escape"
"""
    _write(tmp_path, monkeypatch, body)
    with pytest.raises(config.ConfigError, match="key_prefix"):
        config.load()


def test_negative_price_rejected(tmp_path, monkeypatch):
    body = REQUIRED + """
[tos]
bucket = "bkt"
region = "cn-hongkong"

[pricing]
cny_per_hour = -1
"""
    _write(tmp_path, monkeypatch, body)
    with pytest.raises(config.ConfigError, match="cny_per_hour"):
        config.load()


def test_missing_required_field(tmp_path, monkeypatch):
    body = """
[credentials]
api_key = "k"
access_key_id = ""
secret_access_key = "s"

[tos]
bucket = "b"
region = "cn-hongkong"
"""
    _write(tmp_path, monkeypatch, body)
    with pytest.raises(config.ConfigError, match="access_key_id"):
        config.load()
