"""Regression tests covering review-identified gaps:
- config: type validation (gc.enabled string / cny_per_hour string / bucket case)
- config: load_or_die error stream uses [bytedance-asr] prefix
- cli: cmd_init / cmd_status paths; --audio-format choices
- tos: upload Timeout retry; list_objects + delete_object wrap network errors;
       list_objects truncated warning
- api: poll JSON decode error becomes AsrError(stage="poll")
"""
from __future__ import annotations

import pytest
import requests

from bytedance_asr import api, cli, config, tos


# --- config type validation ---

REQUIRED = """\
[credentials]
api_key = "k"
access_key_id = "AKLT"
secret_access_key = "s"

[tos]
bucket = "bkt"
region = "cn-hongkong"
"""


def _write_cfg(tmp_path, monkeypatch, body):
    p = tmp_path / "config.toml"
    p.write_text(body, encoding="utf-8")
    monkeypatch.setattr(config, "CONFIG_PATH", p)


def test_gc_enabled_string_rejected(tmp_path, monkeypatch):
    _write_cfg(tmp_path, monkeypatch, REQUIRED + '\n[gc]\nenabled = "false"\n')
    with pytest.raises(config.ConfigError, match="gc.enabled"):
        config.load()


def test_cny_per_hour_string_rejected(tmp_path, monkeypatch):
    _write_cfg(tmp_path, monkeypatch, REQUIRED + '\n[pricing]\ncny_per_hour = "0.5"\n')
    with pytest.raises(config.ConfigError, match="cny_per_hour"):
        config.load()


def test_cny_per_hour_bool_rejected(tmp_path, monkeypatch):
    """bool is a subtype of int — guard explicitly so true/false don't sneak in."""
    _write_cfg(tmp_path, monkeypatch, REQUIRED + "\n[pricing]\ncny_per_hour = true\n")
    with pytest.raises(config.ConfigError, match="cny_per_hour"):
        config.load()


def test_bucket_uppercase_rejected(tmp_path, monkeypatch):
    body = REQUIRED.replace('bucket = "bkt"', 'bucket = "MyBucket"')
    _write_cfg(tmp_path, monkeypatch, body)
    with pytest.raises(config.ConfigError, match="tos.bucket"):
        config.load()


def test_bucket_too_short_rejected(tmp_path, monkeypatch):
    body = REQUIRED.replace('bucket = "bkt"', 'bucket = "ab"')
    _write_cfg(tmp_path, monkeypatch, body)
    with pytest.raises(config.ConfigError, match="tos.bucket"):
        config.load()


def test_bucket_trailing_hyphen_rejected(tmp_path, monkeypatch):
    body = REQUIRED.replace('bucket = "bkt"', 'bucket = "bad-"')
    _write_cfg(tmp_path, monkeypatch, body)
    with pytest.raises(config.ConfigError, match="tos.bucket"):
        config.load()


def test_load_or_die_emits_bytedance_asr_prefix(tmp_path, monkeypatch, capsys):
    """ConfigError stream must follow the rest of the CLI's stderr format."""
    _write_cfg(tmp_path, monkeypatch, REQUIRED + '\n[gc]\nenabled = "false"\n')
    with pytest.raises(SystemExit) as excinfo:
        config.load_or_die()
    assert excinfo.value.code == 2
    err = capsys.readouterr().err
    assert "[bytedance-asr] FAILED stage=config" in err
    assert "gc.enabled" in err


def test_load_or_die_multiline_error_only_first_line_is_failed(monkeypatch, tmp_path, capsys):
    """`Config not found` is multi-line (error + hint). Only the first line
    should be tagged FAILED; subsequent hint lines must be plain log."""
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "missing.toml")
    with pytest.raises(SystemExit):
        config.load_or_die()
    err_lines = [l for l in capsys.readouterr().err.splitlines() if l.startswith("[bytedance-asr]")]
    failed = [l for l in err_lines if "FAILED stage=config" in l]
    assert len(failed) == 1, f"want exactly one FAILED line, got: {err_lines}"
    # Hint line(s) follow without the FAILED tag
    assert any("init" in l and "FAILED" not in l for l in err_lines)


def test_section_must_be_table_not_string(tmp_path, monkeypatch):
    body = """
credentials = "oops, wrong shape"

[tos]
bucket = "bkt"
region = "cn-hongkong"
"""
    _write_cfg(tmp_path, monkeypatch, body)
    with pytest.raises(config.ConfigError, match=r"\[credentials\] section"):
        config.load()


def test_string_field_rejects_non_string_type(tmp_path, monkeypatch):
    """`bucket = 123` must NOT silently coerce to "123"."""
    body = """
[credentials]
api_key = "k"
access_key_id = "AKLT"
secret_access_key = "s"

[tos]
bucket = 123
region = "cn-hongkong"
"""
    _write_cfg(tmp_path, monkeypatch, body)
    with pytest.raises(config.ConfigError, match="tos.bucket"):
        config.load()


def test_config_non_utf8_file_becomes_config_error(tmp_path, monkeypatch):
    p = tmp_path / "config.toml"
    p.write_bytes(b"\xff\xfe[credentials]\napi_key = \"x\"")  # invalid UTF-8 BOM
    monkeypatch.setattr(config, "CONFIG_PATH", p)
    with pytest.raises(config.ConfigError, match="UTF-8"):
        config.load()


def test_list_objects_not_truncated_does_not_warn(monkeypatch, capsys):
    """Reverse case for the IsTruncated warning."""
    body = """{
        "KeyCount": 5,
        "IsTruncated": false,
        "Contents": [
            {"Key": "bytedance-asr-cli-20260101000000-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee.m4a",
             "LastModified": "2026-01-01T00:00:00.000Z"}
        ]
    }"""

    class FakeResp:
        status_code = 200
        text = body

    monkeypatch.setattr(tos.requests, "get", lambda *a, **k: FakeResp())
    tos.list_objects(_make_cfg(), "bytedance-asr-cli-")
    err = capsys.readouterr().err
    assert "list truncated" not in err


def test_safe_delete_swallows_unexpected_exception(monkeypatch, capsys):
    """safe_delete promises 'never raise' — even non-AsrError exceptions
    (e.g. a malformed signing input) must be absorbed."""
    def boom(*_a, **_k):
        raise RuntimeError("totally unexpected")

    monkeypatch.setattr(tos, "delete_object", boom)
    ok = tos.safe_delete(_make_cfg(), "bytedance-asr-cli-foo.m4a")
    assert ok is False
    err = capsys.readouterr().err
    assert "delete failed" in err
    assert "totally unexpected" in err


# --- cli init / status / audio-format ---

@pytest.fixture
def isolate_config_path(tmp_path, monkeypatch):
    monkeypatch.setattr(cli.config, "CONFIG_PATH", tmp_path / "config.toml")
    monkeypatch.setattr(cli.config, "CONFIG_DIR", tmp_path)


def test_cmd_init_writes_template_when_missing(isolate_config_path, capsys):
    rc = cli.main(["init"])
    assert rc == cli.EXIT_OK
    assert cli.config.CONFIG_PATH.exists()
    err = capsys.readouterr().err
    assert "wrote config template" in err


def test_cmd_init_does_not_overwrite_without_force(isolate_config_path, capsys):
    cli.config.CONFIG_PATH.write_text("user-edited content", encoding="utf-8")
    rc = cli.main(["init"])
    assert rc == cli.EXIT_OK
    assert cli.config.CONFIG_PATH.read_text(encoding="utf-8") == "user-edited content"
    err = capsys.readouterr().err
    assert "leaving as-is" in err


def test_cmd_init_force_overwrites(isolate_config_path, capsys):
    cli.config.CONFIG_PATH.write_text("user-edited content", encoding="utf-8")
    rc = cli.main(["init", "--force"])
    assert rc == cli.EXIT_OK
    body = cli.config.CONFIG_PATH.read_text(encoding="utf-8")
    assert "[credentials]" in body
    assert "user-edited content" not in body


def test_cmd_status_no_config(isolate_config_path, capsys):
    rc = cli.main(["status"])
    assert rc == cli.EXIT_UNHEALTHY
    err = capsys.readouterr().err
    assert "status: FAIL config not found" in err


def test_cmd_status_bad_config(isolate_config_path, capsys):
    cli.config.CONFIG_PATH.write_text("not toml at all =", encoding="utf-8")
    rc = cli.main(["status"])
    assert rc == cli.EXIT_UNHEALTHY
    err = capsys.readouterr().err
    assert "status: FAIL" in err


def test_cmd_status_unhealthy_uses_named_constant():
    """Magic number 1 was replaced with EXIT_UNHEALTHY."""
    assert cli.EXIT_UNHEALTHY == 1


def test_audio_format_argparse_rejects_garbage():
    """argparse choices=AUDIO_FORMATS prevents `mp33` / `m4a/x` etc."""
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["transcribe", "x.m4a", "--audio-format", "mp33"])


def test_audio_format_invalid_extension_message_says_audio_format(capsys):
    """The hint must point to --audio-format, NOT --format (which is output)."""
    with pytest.raises(SystemExit) as excinfo:
        cli._detect_format("audio.weird", None)
    assert excinfo.value.code == cli.EXIT_USAGE
    err = capsys.readouterr().err
    assert "--audio-format" in err
    # Guard: the literal string "--format <" is the old wrong hint shape.
    assert "--format <" not in err


def test_audio_format_override_unknown_value_rejected_with_clear_message(capsys):
    """`--audio-format mp33` should fail at _detect_format with a usage error."""
    with pytest.raises(SystemExit) as excinfo:
        cli._detect_format("audio.bin", "mp33")
    assert excinfo.value.code == cli.EXIT_USAGE
    err = capsys.readouterr().err
    assert "unknown --audio-format" in err
    assert "mp33" in err


# --- tos network error wrapping ---

class _NetException(requests.exceptions.ConnectionError):
    pass


def _make_cfg():
    return config.Config(
        api_key="k", access_key_id="AKLT-x", secret_access_key="sk",
        tos_bucket="bkt", tos_region="cn-hongkong",
    )


def test_upload_wraps_timeout_into_asr_error(monkeypatch, tmp_path):
    audio = tmp_path / "a.m4a"
    audio.write_bytes(b"x")

    def boom(*_a, **_k):
        raise requests.exceptions.Timeout("PUT timed out after 120s")

    monkeypatch.setattr(tos.requests, "put", boom)
    monkeypatch.setattr(tos.time, "sleep", lambda _s: None)

    with pytest.raises(api.AsrError) as ei:
        tos.upload(audio, "m4a", _make_cfg())
    assert ei.value.stage == "upload"
    assert "Timeout" in ei.value.message or "timed out" in ei.value.message


def test_list_objects_wraps_network_error(monkeypatch):
    def boom(*_a, **_k):
        raise requests.exceptions.ConnectionError("dns failed")

    monkeypatch.setattr(tos.requests, "get", boom)
    with pytest.raises(api.AsrError) as ei:
        tos.list_objects(_make_cfg(), "bytedance-asr-cli-")
    assert ei.value.stage == "gc"
    assert "network error" in ei.value.message


def test_delete_object_wraps_network_error(monkeypatch):
    def boom(*_a, **_k):
        raise requests.exceptions.Timeout("delete timed out")

    monkeypatch.setattr(tos.requests, "delete", boom)
    with pytest.raises(api.AsrError) as ei:
        tos.delete_object(_make_cfg(), "bytedance-asr-cli-foo.m4a")
    assert ei.value.stage == "gc"


def test_safe_delete_does_not_raise_on_network_error(monkeypatch, capsys):
    """Top-level guarantee: safe_delete must absorb any failure (no traceback)."""
    def boom(*_a, **_k):
        raise requests.exceptions.ConnectionError("drop")

    monkeypatch.setattr(tos.requests, "delete", boom)
    ok = tos.safe_delete(_make_cfg(), "bytedance-asr-cli-foo.m4a")
    assert ok is False
    err = capsys.readouterr().err
    assert "delete failed" in err


def test_list_objects_logs_truncated_warning(monkeypatch, capsys):
    truncated_body = """{
        "KeyCount": 1000,
        "IsTruncated": true,
        "Contents": [
            {"Key": "bytedance-asr-cli-20260101000000-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee.m4a",
             "LastModified": "2026-01-01T00:00:00.000Z"}
        ]
    }"""

    class FakeResp:
        status_code = 200
        text = truncated_body

    monkeypatch.setattr(tos.requests, "get", lambda *a, **k: FakeResp())

    rows = tos.list_objects(_make_cfg(), "bytedance-asr-cli-")
    assert len(rows) == 1
    err = capsys.readouterr().err
    assert "list truncated" in err


def test_list_objects_invalid_body_becomes_asr_error(monkeypatch):
    """If the LIST response is non-JSON garbage, gc must raise AsrError(stage=gc),
    not let ParseError / JSONDecodeError leak as a traceback."""
    class FakeResp:
        status_code = 200
        text = "<html>oops, surprise html error page</html>"

    monkeypatch.setattr(tos.requests, "get", lambda *a, **k: FakeResp())

    with pytest.raises(api.AsrError) as ei:
        tos.list_objects(_make_cfg(), "bytedance-asr-cli-")
    assert ei.value.stage == "gc"
    assert "invalid body" in ei.value.message


# --- api JSON decode error ---

def test_poll_invalid_json_body_becomes_asr_error(monkeypatch):
    class FakeResp:
        status_code = 200
        headers = {"X-Api-Status-Code": "20000000"}
        text = "<html>500 Internal Error</html>"

        def json(self):
            raise ValueError("Expecting value: line 1 column 1 (char 0)")

    monkeypatch.setattr(api.requests, "post", lambda *a, **k: FakeResp())
    monkeypatch.setattr(api.time, "sleep", lambda _s: None)

    with pytest.raises(api.AsrError) as ei:
        api.poll(_make_cfg(), "rid-bad", timeout=10, interval=1)
    assert ei.value.stage == "poll"
    assert ei.value.request_id == "rid-bad"
    assert "not valid JSON" in ei.value.message


# --- poll wall-clock timeout ---

def test_poll_timeout_uses_real_wall_clock(monkeypatch):
    """`elapsed += interval` only counts sleeps; request latency must also count
    against `--timeout`. Simulate slow requests + monotonic clock advancing."""
    fake_now = [1000.0]

    def fake_monotonic():
        return fake_now[0]

    def fake_post(*_a, **_k):
        # Simulate a slow request that itself eats 5 seconds
        fake_now[0] += 5.0

        class R:
            status_code = 200
            headers = {"X-Api-Status-Code": "20000001"}  # in_progress
            text = ""
        return R()

    def fake_sleep(seconds):
        fake_now[0] += seconds

    monkeypatch.setattr(api.time, "monotonic", fake_monotonic)
    monkeypatch.setattr(api.time, "sleep", fake_sleep)
    monkeypatch.setattr(api.requests, "post", fake_post)

    with pytest.raises(api.AsrError) as ei:
        api.poll(_make_cfg(), "rid-slow", timeout=20, interval=3)
    assert ei.value.stage == "poll"
    # Must time out around 20s of monotonic advance, NOT after 20 iterations of `+= 3`
    assert "wall-clock" in ei.value.message
    # Also: total simulated elapsed must be at least the timeout
    assert fake_now[0] - 1000.0 >= 20.0


# --- auth probe rejection ---

def test_auth_probe_rejects_invalid_api_key_status(monkeypatch):
    class R:
        status_code = 200
        headers = {
            "X-Api-Status-Code": "40400001",
            "X-Api-Message": "invalid api key",
        }

    monkeypatch.setattr(api.requests, "post", lambda *a, **k: R())
    ok, msg = api.auth_probe(_make_cfg())
    assert ok is False
    assert "auth rejected" in msg
    assert "40400001" in msg


def test_auth_probe_rejects_by_message_text(monkeypatch):
    class R:
        status_code = 200
        headers = {
            "X-Api-Status-Code": "50000000",  # status code itself looks server-side
            "X-Api-Message": "Unauthorized: missing token",
        }

    monkeypatch.setattr(api.requests, "post", lambda *a, **k: R())
    ok, msg = api.auth_probe(_make_cfg())
    assert ok is False
    assert "auth rejected" in msg


def test_auth_probe_accepts_task_not_found_as_ok(monkeypatch):
    """45000003 = 'cannot find task' for our bogus request_id is the CORRECT
    reachability signal — auth went through, only the lookup failed."""
    class R:
        status_code = 200
        headers = {
            "X-Api-Status-Code": "45000003",
            "X-Api-Message": "OperatorWrapper Process failed: cannot find task",
        }

    monkeypatch.setattr(api.requests, "post", lambda *a, **k: R())
    ok, msg = api.auth_probe(_make_cfg())
    assert ok is True
    assert "45000003" in msg


# --- JSON shape validation ---

def test_list_objects_rejects_non_dict_top_level(monkeypatch):
    class R:
        status_code = 200
        text = "[]"

    monkeypatch.setattr(tos.requests, "get", lambda *a, **k: R())
    with pytest.raises(api.AsrError) as ei:
        tos.list_objects(_make_cfg(), "bytedance-asr-cli-")
    assert ei.value.stage == "gc"
    assert "JSON object at top level" in ei.value.message or "invalid body" in ei.value.message


def test_list_objects_rejects_contents_not_list(monkeypatch):
    class R:
        status_code = 200
        text = '{"Contents": {"Key": "x", "LastModified": "2026-01-01T00:00:00.000Z"}}'

    monkeypatch.setattr(tos.requests, "get", lambda *a, **k: R())
    with pytest.raises(api.AsrError) as ei:
        tos.list_objects(_make_cfg(), "bytedance-asr-cli-")
    assert ei.value.stage == "gc"


def test_list_objects_skips_non_dict_contents_items(monkeypatch):
    """Item that isn't a dict should be skipped, not crash."""
    body = '{"Contents": ["not-a-dict", {"Key": "bytedance-asr-cli-x.m4a", "LastModified": "2026-01-01T00:00:00.000Z"}]}'

    class R:
        status_code = 200
        text = body

    monkeypatch.setattr(tos.requests, "get", lambda *a, **k: R())
    rows = tos.list_objects(_make_cfg(), "bytedance-asr-cli-")
    assert len(rows) == 1


# --- isfinite for cny_per_hour ---

@pytest.mark.parametrize("bad_value", ["nan", "inf", "-inf"])
def test_cny_per_hour_rejects_non_finite(tmp_path, monkeypatch, bad_value):
    body = REQUIRED + f"\n[pricing]\ncny_per_hour = {bad_value}\n"
    _write_cfg(tmp_path, monkeypatch, body)
    with pytest.raises(config.ConfigError, match="cny_per_hour"):
        config.load()


# --- cli does NOT run GC for missing local file ---

def test_cli_transcribe_missing_file_skips_gc(monkeypatch, tmp_path):
    monkeypatch.setattr(cli.config, "load_or_die", lambda: _make_cfg())
    called = []
    monkeypatch.setattr(cli.tos, "gc", lambda *a, **k: called.append("gc"))
    monkeypatch.setattr(cli.tos, "upload", lambda *a, **k: called.append("upload"))

    rc = cli.main(["transcribe", str(tmp_path / "does_not_exist.m4a")])
    assert rc == cli.EXIT_USAGE
    assert called == []  # GC must NOT have run


# --- gc end-to-end integration: prefix + name filter + age filter all enforced ---

def test_gc_integration_only_deletes_our_expired_objects(monkeypatch):
    """Critical safety guarantee: GC must only touch objects that match BOTH
    `is_our_object` AND `select_expired`. Mock LIST + DELETE and assert."""
    now = 1_000_000.0
    list_body = (
        '{"KeyCount": 4, "IsTruncated": false, "Contents": ['
        # ours, expired (4h old) -- SHOULD be deleted
        '{"Key": "bytedance-asr-cli-20260510120000-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee.m4a",'
        f' "LastModified": "{__import__("datetime").datetime.fromtimestamp(now - 4*3600, __import__("datetime").timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")}"}},'
        # ours, fresh (1min old) -- MUST be kept
        '{"Key": "bytedance-asr-cli-20260510130000-11111111-2222-3333-4444-555555555555.mp3",'
        f' "LastModified": "{__import__("datetime").datetime.fromtimestamp(now - 60, __import__("datetime").timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")}"}},'
        # NOT ours (no uuid), expired -- MUST NOT be touched (defence in depth)
        '{"Key": "bytedance-asr-cli-not-our-naming.m4a",'
        f' "LastModified": "{__import__("datetime").datetime.fromtimestamp(now - 4*3600, __import__("datetime").timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")}"}},'
        # totally unrelated user file (LIST shouldn't return it; we test the basename filter regardless)
        '{"Key": "bytedance-asr-cli-customer-data.m4a",'
        f' "LastModified": "{__import__("datetime").datetime.fromtimestamp(now - 4*3600, __import__("datetime").timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")}"}}'
        ']}'
    )

    class ListResp:
        status_code = 200
        text = list_body

    deleted: list[str] = []

    class DelResp:
        status_code = 204
        text = ""

    def fake_delete(url, **_kwargs):
        # extract object key from URL (last path segment, urldecoded)
        from urllib.parse import urlparse, unquote
        path = urlparse(url).path.lstrip("/")
        deleted.append(unquote(path))
        return DelResp()

    monkeypatch.setattr(tos.requests, "get", lambda *a, **k: ListResp())
    monkeypatch.setattr(tos.requests, "delete", fake_delete)
    monkeypatch.setattr(tos.time, "time", lambda: now)

    cfg = _make_cfg()
    deleted_count = tos.gc(cfg, force=True)
    assert deleted_count == 1
    assert len(deleted) == 1
    assert deleted[0].endswith("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee.m4a")
    # Sanity: the non-our + the fresh + the customer-data MUST NOT have been deleted
    for k in deleted:
        assert "customer-data" not in k
        assert "not-our-naming" not in k
