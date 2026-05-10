"""CLI argparse + error-path logging."""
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


@pytest.fixture
def fake_config(monkeypatch):
    monkeypatch.setattr(cli.config, "load_or_die", lambda: FAKE_CFG)


def test_parser_recognises_resume():
    args = cli.build_parser().parse_args(["resume", "abc-123"])
    assert args.command == "resume"
    assert args.request_id == "abc-123"
    assert args.timeout == 600
    assert args.format == "json"


def test_parser_resume_flags():
    args = cli.build_parser().parse_args(
        ["resume", "abc", "--format", "raw-json", "--timeout", "30", "--out", "/tmp/x.json"]
    )
    assert args.format == "raw-json"
    assert args.timeout == 30
    assert args.out == "/tmp/x.json"


def test_parser_rejects_unknown_format():
    import pytest
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["resume", "abc", "--format", "paragraph"])


def test_parser_transcribe_audio_format_renamed():
    args = cli.build_parser().parse_args(
        ["transcribe", "a.weird", "--audio-format", "mp3"]
    )
    assert args.fmt == "mp3"


def test_parser_transcribe_basic():
    args = cli.build_parser().parse_args(["transcribe", "audio.m4a"])
    assert args.command == "transcribe"
    assert args.audio == "audio.m4a"
    assert args.no_speakers is False


def test_resume_poll_failure_logs_request_id_and_resume_hint(
    fake_config, monkeypatch, capsys
):
    def fake_poll(cfg, request_id, **_kwargs):
        raise api.AsrError(
            "poll", "API failure: status=99999999 message='oops'", request_id=request_id
        )

    monkeypatch.setattr(cli.api, "poll", fake_poll)

    rc = cli.main(["resume", "abc-123"])
    assert rc == cli.EXIT_ASR_ERROR
    err = capsys.readouterr().err
    assert "FAILED" in err
    assert "stage=poll" in err
    assert "request_id=abc-123" in err
    assert "bytedance-asr resume abc-123" in err


def test_transcribe_submit_failure_logs_request_id(fake_config, monkeypatch, capsys):
    def fake_submit(cfg, url, fmt, **_kwargs):
        raise api.AsrError("submit", "API rejected: status=4040000", request_id="rid-99")

    monkeypatch.setattr(cli.api, "submit", fake_submit)

    rc = cli.main(["transcribe", "https://example.com/audio.m4a"])
    assert rc == cli.EXIT_ASR_ERROR
    err = capsys.readouterr().err
    assert "stage=submit" in err
    assert "request_id=rid-99" in err


def test_transcribe_upload_failure_logs_stage_upload(fake_config, monkeypatch, capsys, tmp_path):
    fake_audio = tmp_path / "x.m4a"
    fake_audio.write_bytes(b"fake")

    def fake_upload(*_a, **_k):
        raise api.AsrError("upload", "TOS rejected upload: http=403")

    monkeypatch.setattr(cli.tos, "upload", fake_upload)

    rc = cli.main(["transcribe", str(fake_audio)])
    assert rc == cli.EXIT_ASR_ERROR
    err = capsys.readouterr().err
    assert "stage=upload" in err
    assert "http=403" in err


def test_resume_success_writes_default_file_and_silent_stdout(
    fake_config, monkeypatch, capsys, tmp_path
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        cli.api,
        "poll",
        lambda *a, **k: {
            "audio_info": {"duration": 1234},
            "result": {"text": "hello world", "utterances": []},
        },
    )

    rc = cli.main(["resume", "rid-ok", "--format", "plain-text"])
    assert rc == cli.EXIT_OK
    captured = capsys.readouterr()
    assert captured.out == ""  # stdout MUST stay silent
    default = tmp_path / ".bytedance-asr" / "rid-ok.txt"
    assert default.read_text(encoding="utf-8") == "hello world"
    assert "done: request_id=rid-ok" in captured.err
    assert "audio_duration=1234ms" in captured.err
    assert f"wrote output: {default.resolve()}" in captured.err


def test_resume_explicit_out_path_overrides_default_and_keeps_stdout_silent(
    fake_config, monkeypatch, capsys, tmp_path
):
    monkeypatch.setattr(
        cli.api,
        "poll",
        lambda *a, **k: {"result": {"text": "x", "utterances": []}},
    )
    out_file = tmp_path / "sub" / "t.txt"

    rc = cli.main(["resume", "rid", "--out", str(out_file), "--format", "plain-text"])
    assert rc == cli.EXIT_OK
    assert out_file.read_text(encoding="utf-8") == "x"
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "wrote output" in captured.err
    assert str(out_file.resolve()) in captured.err


def test_format_raw_json_default_path_uses_raw_dot_json_extension(
    fake_config, monkeypatch, capsys, tmp_path
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        cli.api,
        "poll",
        lambda *a, **k: {"result": {"text": "x", "utterances": []}},
    )

    rc = cli.main(["resume", "rid-rj", "--format", "raw-json"])
    assert rc == cli.EXIT_OK
    default = tmp_path / ".bytedance-asr" / "rid-rj.raw.json"
    assert default.exists()
    assert '"text": "x"' in default.read_text(encoding="utf-8")
    assert capsys.readouterr().out == ""


def test_format_json_default_path_uses_json_extension_and_carries_meta(
    fake_config, monkeypatch, capsys, tmp_path
):
    import json as _json
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        cli.api,
        "poll",
        lambda *a, **k: {
            "audio_info": {"duration": 3_600_000},
            "result": {
                "text": "hi",
                "utterances": [
                    {"start_time": 0, "end_time": 1500, "text": "hi", "additions": {"speaker": "1"}}
                ],
            },
        },
    )

    rc = cli.main(["resume", "rid-j", "--format", "json"])
    assert rc == cli.EXIT_OK
    default = tmp_path / ".bytedance-asr" / "rid-j.json"
    assert default.exists()
    body = _json.loads(default.read_text(encoding="utf-8"))
    assert body["schema"] == "bytedance-asr-cli/v1"
    assert body["request_id"] == "rid-j"
    assert body["audio"]["duration_ms"] == 3_600_000
    # default Config in this test sets cny_per_hour=0.8 (Config dataclass default)
    assert body["cost"]["cny_per_hour"] == 0.8
    assert body["cost"]["cny"] == 0.8  # 1h × 0.8
    sent = body["transcript"]["sentences"][0]
    assert sent["start_ms"] == 0
    assert sent["speaker"] == "1"
    # resume → audio.format/filename are null (we don't know what was uploaded)
    assert body["audio"]["format"] is None
    assert body["audio"]["filename"] is None


def test_transcribe_local_file_carries_audio_filename(
    fake_config, monkeypatch, capsys, tmp_path
):
    import json as _json
    monkeypatch.chdir(tmp_path)
    audio = tmp_path / "meeting.m4a"
    audio.write_bytes(b"fake")
    monkeypatch.setattr(cli.tos, "gc", lambda *a, **k: 0)
    monkeypatch.setattr(cli.tos, "upload", lambda *a, **k: ("https://x/y.m4a", "key"))
    monkeypatch.setattr(cli.tos, "safe_delete", lambda *a, **k: True)
    monkeypatch.setattr(cli.api, "submit", lambda *a, **k: "rid-tx")
    monkeypatch.setattr(
        cli.api, "poll",
        lambda *a, **k: {
            "audio_info": {"duration": 1000},
            "result": {"text": "hi", "utterances": []},
        },
    )

    rc = cli.main(["transcribe", str(audio), "--format", "json"])
    assert rc == cli.EXIT_OK
    body = _json.loads((tmp_path / ".bytedance-asr" / "rid-tx.json").read_text(encoding="utf-8"))
    assert body["audio"]["filename"] == "meeting.m4a"
    assert body["audio"]["format"] == "m4a"


def test_transcribe_url_passthrough_extracts_basename_from_url(
    fake_config, monkeypatch, tmp_path
):
    import json as _json
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli.api, "submit", lambda *a, **k: "rid-url")
    monkeypatch.setattr(
        cli.api, "poll",
        lambda *a, **k: {
            "audio_info": {"duration": 1000},
            "result": {"text": "x", "utterances": []},
        },
    )

    rc = cli.main([
        "transcribe",
        "https://cdn.example.com/2026/05/episode-42.mp3",
        "--format", "json",
    ])
    assert rc == cli.EXIT_OK
    body = _json.loads((tmp_path / ".bytedance-asr" / "rid-url.json").read_text(encoding="utf-8"))
    assert body["audio"]["filename"] == "episode-42.mp3"
    assert body["audio"]["format"] == "mp3"


def test_format_srt_default_path_uses_srt_extension(
    fake_config, monkeypatch, capsys, tmp_path
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        cli.api,
        "poll",
        lambda *a, **k: {
            "result": {
                "text": "",
                "utterances": [
                    {"start_time": 0, "end_time": 1500, "text": "hi", "additions": {"speaker": "1"}}
                ],
            }
        },
    )

    rc = cli.main(["resume", "rid-srt", "--format", "srt"])
    assert rc == cli.EXIT_OK
    out = (tmp_path / ".bytedance-asr" / "rid-srt.srt").read_text(encoding="utf-8")
    assert "1\n00:00:00,000 --> 00:00:01,500\nSpeaker 1: hi" in out


def test_format_vtt_default_path_uses_vtt_extension_with_header(
    fake_config, monkeypatch, capsys, tmp_path
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        cli.api,
        "poll",
        lambda *a, **k: {
            "result": {
                "text": "",
                "utterances": [
                    {"start_time": 0, "end_time": 1500, "text": "hi"}
                ],
            }
        },
    )

    rc = cli.main(["resume", "rid-vtt", "--format", "vtt"])
    assert rc == cli.EXIT_OK
    out = (tmp_path / ".bytedance-asr" / "rid-vtt.vtt").read_text(encoding="utf-8")
    assert out.startswith("WEBVTT\n")
    assert "00:00:00.000 --> 00:00:01.500" in out
