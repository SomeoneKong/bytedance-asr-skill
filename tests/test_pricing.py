"""Cost calculation in the done summary."""
from __future__ import annotations

from bytedance_asr import cli, config

CFG = config.Config(
    api_key="k", access_key_id="a", secret_access_key="s",
    tos_bucket="b", tos_region="cn-hongkong",
    cny_per_hour=0.8,
)


def test_summary_includes_cost_for_known_duration():
    data = {
        "audio_info": {"duration": 1_800_000},  # 30 min
        "result": {"text": "abc", "utterances": [{"text": "x"}]},
    }
    s = cli._summarise(data, CFG)
    # 30min @ 0.8 CNY/h = 0.4 CNY
    assert "audio_duration=1800000ms" in s
    assert "cost=0.4000CNY" in s
    assert "@0.8CNY/h" in s
    assert "chars=3" in s
    assert "utterances=1" in s


def test_summary_omits_cost_when_no_duration():
    data = {"result": {"text": "x", "utterances": []}}
    s = cli._summarise(data, CFG)
    assert "cost=" not in s
    assert "audio_duration=" not in s


def test_summary_uses_configured_rate():
    cfg = config.Config(
        api_key="k", access_key_id="a", secret_access_key="s",
        tos_bucket="b", tos_region="cn-hongkong",
        cny_per_hour=2.5,
    )
    data = {
        "audio_info": {"duration": 3_600_000},  # 1h
        "result": {"text": "", "utterances": []},
    }
    s = cli._summarise(data, cfg)
    assert "cost=2.5000CNY" in s
    assert "@2.5CNY/h" in s
