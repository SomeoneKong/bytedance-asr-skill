"""CLI integration: gc subcommand + transcribe pipeline (gc -> upload -> submit -> poll -> delete)."""
from __future__ import annotations

import pytest

from bytedance_asr import api, cli, config

FAKE_CFG = config.Config(
    api_key="key",
    access_key_id="AKLT-x",
    secret_access_key="sk",
    tos_bucket="bucket-x",
    tos_region="cn-hongkong",
)
FAKE_CFG_GC_OFF = config.Config(
    api_key="key",
    access_key_id="AKLT-x",
    secret_access_key="sk",
    tos_bucket="bucket-x",
    tos_region="cn-hongkong",
    gc_enabled=False,
)
FAKE_KEY = "bytedance-asr-cli-20260510120000-3c6f1d8a-4b7e-4c91-8d23-a1b2c3d4e5f6.m4a"


@pytest.fixture
def fake_config(monkeypatch):
    monkeypatch.setattr(cli.config, "load_or_die", lambda: FAKE_CFG)


@pytest.fixture
def fake_config_gc_off(monkeypatch):
    monkeypatch.setattr(cli.config, "load_or_die", lambda: FAKE_CFG_GC_OFF)


def test_parser_recognises_gc():
    args = cli.build_parser().parse_args(["gc"])
    assert args.command == "gc"


def test_cmd_gc_invokes_tos_gc_with_force_true(fake_config, monkeypatch):
    captured: dict = {}

    def fake_gc(cfg, **kwargs):
        captured.update(kwargs)
        return 0

    monkeypatch.setattr(cli.tos, "gc", fake_gc)
    rc = cli.main(["gc"])
    assert rc == cli.EXIT_OK
    assert captured.get("force") is True


def test_cmd_gc_failure_logs_and_exits_3(fake_config, monkeypatch, capsys):
    def fake_gc(cfg, **_):
        raise api.AsrError("gc", "TOS list failed: http=403")

    monkeypatch.setattr(cli.tos, "gc", fake_gc)
    rc = cli.main(["gc"])
    assert rc == cli.EXIT_ASR_ERROR
    err = capsys.readouterr().err
    assert "FAILED stage=gc" in err
    assert "http=403" in err


def test_transcribe_pipeline_order_gc_upload_submit_poll_delete(
    fake_config, monkeypatch, tmp_path
):
    monkeypatch.chdir(tmp_path)
    audio = tmp_path / "a.m4a"
    audio.write_bytes(b"x")
    order: list[str] = []

    monkeypatch.setattr(cli.tos, "gc", lambda *a, **k: order.append("gc") or 0)
    monkeypatch.setattr(
        cli.tos, "upload",
        lambda *a, **k: (order.append("upload") or ("https://x/y.m4a", FAKE_KEY)),
    )
    monkeypatch.setattr(
        cli.tos, "safe_delete",
        lambda cfg, key: order.append(f"delete:{key}") or True,
    )
    monkeypatch.setattr(cli.api, "submit", lambda *a, **k: order.append("submit") or "rid-1")
    monkeypatch.setattr(
        cli.api, "poll",
        lambda *a, **k: order.append("poll")
        or {"result": {"text": "x", "utterances": []}},
    )

    rc = cli.main(["transcribe", str(audio)])
    assert rc == cli.EXIT_OK
    assert order == ["gc", "upload", "submit", "poll", f"delete:{FAKE_KEY}"]


def test_transcribe_url_skips_gc_upload_and_delete(fake_config, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    called: list[str] = []
    monkeypatch.setattr(cli.tos, "gc", lambda *a, **k: called.append("gc") or 0)
    monkeypatch.setattr(cli.tos, "upload", lambda *a, **k: called.append("upload"))
    monkeypatch.setattr(cli.tos, "safe_delete", lambda *a, **k: called.append("delete"))
    monkeypatch.setattr(cli.api, "submit", lambda *a, **k: "rid")
    monkeypatch.setattr(
        cli.api, "poll", lambda *a, **k: {"result": {"text": "ok", "utterances": []}}
    )

    rc = cli.main(["transcribe", "https://other.example.com/x.mp3"])
    assert rc == cli.EXIT_OK
    assert called == []


def test_transcribe_proceeds_when_gc_fails(fake_config, monkeypatch, capsys, tmp_path):
    monkeypatch.chdir(tmp_path)
    audio = tmp_path / "a.m4a"
    audio.write_bytes(b"x")
    monkeypatch.setattr(
        cli.tos, "gc",
        lambda *a, **k: (_ for _ in ()).throw(api.AsrError("gc", "list 500")),
    )
    monkeypatch.setattr(cli.tos, "upload", lambda *a, **k: ("https://x/y.m4a", FAKE_KEY))
    monkeypatch.setattr(cli.tos, "safe_delete", lambda *a, **k: True)
    monkeypatch.setattr(cli.api, "submit", lambda *a, **k: "rid")
    monkeypatch.setattr(
        cli.api, "poll", lambda *a, **k: {"result": {"text": "t", "utterances": []}}
    )

    rc = cli.main(["transcribe", str(audio)])
    assert rc == cli.EXIT_OK
    err = capsys.readouterr().err
    assert "gc skipped" in err
    assert "list 500" in err


def test_transcribe_deletes_object_when_submit_fails(
    fake_config, monkeypatch, tmp_path
):
    audio = tmp_path / "a.m4a"
    audio.write_bytes(b"x")
    deleted: list[str] = []

    monkeypatch.setattr(cli.tos, "gc", lambda *a, **k: 0)
    monkeypatch.setattr(cli.tos, "upload", lambda *a, **k: ("https://x/y.m4a", FAKE_KEY))
    monkeypatch.setattr(cli.tos, "safe_delete", lambda cfg, key: deleted.append(key) or True)
    monkeypatch.setattr(
        cli.api, "submit",
        lambda *a, **k: (_ for _ in ()).throw(
            api.AsrError("submit", "rejected", request_id="rid-9")
        ),
    )

    rc = cli.main(["transcribe", str(audio)])
    assert rc == cli.EXIT_ASR_ERROR
    assert deleted == [FAKE_KEY]


def test_transcribe_deletes_object_when_poll_fails(fake_config, monkeypatch, tmp_path):
    """Even on poll/timeout failures we delete — Doubao server has cached
    the audio, and resume only polls (does not GET the audio again)."""
    audio = tmp_path / "a.m4a"
    audio.write_bytes(b"x")
    deleted: list[str] = []

    monkeypatch.setattr(cli.tos, "gc", lambda *a, **k: 0)
    monkeypatch.setattr(cli.tos, "upload", lambda *a, **k: ("https://x/y.m4a", FAKE_KEY))
    monkeypatch.setattr(cli.tos, "safe_delete", lambda cfg, key: deleted.append(key) or True)
    monkeypatch.setattr(cli.api, "submit", lambda *a, **k: "rid-7")
    monkeypatch.setattr(
        cli.api, "poll",
        lambda *a, **k: (_ for _ in ()).throw(
            api.AsrError("poll", "timeout after 600s", request_id="rid-7")
        ),
    )

    rc = cli.main(["transcribe", str(audio)])
    assert rc == cli.EXIT_ASR_ERROR
    assert deleted == [FAKE_KEY]


def test_transcribe_no_delete_when_upload_fails(fake_config, monkeypatch, tmp_path):
    """Upload failure → no object exists → nothing to delete."""
    audio = tmp_path / "a.m4a"
    audio.write_bytes(b"x")
    deleted: list[str] = []

    monkeypatch.setattr(cli.tos, "gc", lambda *a, **k: 0)
    monkeypatch.setattr(
        cli.tos, "upload",
        lambda *a, **k: (_ for _ in ()).throw(api.AsrError("upload", "http=403")),
    )
    monkeypatch.setattr(cli.tos, "safe_delete", lambda cfg, key: deleted.append(key))

    rc = cli.main(["transcribe", str(audio)])
    assert rc == cli.EXIT_ASR_ERROR
    assert deleted == []


def test_transcribe_skips_gc_when_disabled_in_config(
    fake_config_gc_off, monkeypatch, tmp_path
):
    monkeypatch.chdir(tmp_path)
    audio = tmp_path / "a.m4a"
    audio.write_bytes(b"x")
    called: list[str] = []

    monkeypatch.setattr(cli.tos, "gc", lambda *a, **k: called.append("gc") or 0)
    monkeypatch.setattr(cli.tos, "upload", lambda *a, **k: ("https://x/y.m4a", FAKE_KEY))
    monkeypatch.setattr(cli.tos, "safe_delete", lambda *a, **k: True)
    monkeypatch.setattr(cli.api, "submit", lambda *a, **k: "rid")
    monkeypatch.setattr(
        cli.api, "poll", lambda *a, **k: {"result": {"text": "x", "utterances": []}}
    )

    rc = cli.main(["transcribe", str(audio)])
    assert rc == cli.EXIT_OK
    assert called == []


def test_done_log_includes_cost(fake_config, monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    audio = tmp_path / "a.m4a"
    audio.write_bytes(b"x")
    monkeypatch.setattr(cli.tos, "gc", lambda *a, **k: 0)
    monkeypatch.setattr(cli.tos, "upload", lambda *a, **k: ("https://x/y.m4a", FAKE_KEY))
    monkeypatch.setattr(cli.tos, "safe_delete", lambda *a, **k: True)
    monkeypatch.setattr(cli.api, "submit", lambda *a, **k: "rid")
    monkeypatch.setattr(
        cli.api, "poll",
        lambda *a, **k: {
            "audio_info": {"duration": 3_600_000},  # 1 hour
            "result": {"text": "x", "utterances": []},
        },
    )

    rc = cli.main(["transcribe", str(audio)])
    assert rc == cli.EXIT_OK
    err = capsys.readouterr().err
    assert "audio_duration=3600000ms" in err
    # 1 hour @ 0.8 CNY/h = 0.8000 CNY
    assert "cost=0.8000CNY" in err
    assert "@0.8CNY/h" in err
