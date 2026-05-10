"""Output rendering: plain-text / raw-json / srt / vtt."""
from __future__ import annotations

import json

import pytest

from bytedance_asr.formatters import EXT, FORMATS, _ts, render


def _data(utterances, *, fallback_text="fallback", duration=None):
    d = {"result": {"text": fallback_text, "utterances": utterances}}
    if duration is not None:
        d["audio_info"] = {"duration": duration}
    return d


# --- timestamp helper ---

def test_ts_zero():
    assert _ts(0) == "00:00:00.000"
    assert _ts(0, sep=",") == "00:00:00,000"


def test_ts_milliseconds_padding():
    assert _ts(7) == "00:00:00.007"
    assert _ts(70) == "00:00:00.070"


def test_ts_full_hours():
    # 1h 2m 3s 456ms = 3723456 ms
    assert _ts(3_723_456) == "01:02:03.456"
    assert _ts(3_723_456, sep=",") == "01:02:03,456"


def test_ts_handles_none_and_negative():
    assert _ts(None) == "00:00:00.000"
    assert _ts(-100) == "00:00:00.000"


# --- format catalogue ---

def test_format_catalogue_extensions():
    assert set(FORMATS) == {"plain-text", "json", "raw-json", "srt", "vtt"}
    assert EXT == {
        "plain-text": "txt",
        "json": "json",
        "raw-json": "raw.json",
        "srt": "srt",
        "vtt": "vtt",
    }


def test_render_unknown_format_raises():
    with pytest.raises(ValueError, match="unknown format"):
        render({}, fmt="paragraph")


# --- plain-text ---

def test_plain_text_with_speakers_one_line_per_utterance():
    data = _data([
        {"start_time": 0, "end_time": 1500, "text": "hi", "additions": {"speaker": "1"}},
        {"start_time": 1500, "end_time": 2800, "text": "there", "additions": {"speaker": "1"}},
        {"start_time": 2800, "end_time": 3500, "text": "yo", "additions": {"speaker": "2"}},
    ])
    out = render(data, fmt="plain-text")
    lines = out.splitlines()
    assert lines == [
        "[00:00:00.000 - 00:00:01.500] Speaker 1: hi",
        "[00:00:01.500 - 00:00:02.800] Speaker 1: there",
        "[00:00:02.800 - 00:00:03.500] Speaker 2: yo",
    ]


def test_plain_text_no_speakers_omits_speaker_prefix():
    data = _data([
        {"start_time": 100, "end_time": 500, "text": "hello"},
        {"start_time": 500, "end_time": 900, "text": "world"},
    ])
    out = render(data, fmt="plain-text")
    assert out == (
        "[00:00:00.100 - 00:00:00.500] hello\n"
        "[00:00:00.500 - 00:00:00.900] world"
    )


def test_plain_text_falls_back_when_no_utterances():
    data = _data([], fallback_text="all-in-one transcript")
    assert render(data, fmt="plain-text") == "all-in-one transcript"


def test_plain_text_skips_empty_utterances():
    data = _data([
        {"start_time": 0, "end_time": 100, "text": "  "},
        {"start_time": 100, "end_time": 200, "text": "real"},
    ])
    assert render(data, fmt="plain-text") == "[00:00:00.100 - 00:00:00.200] real"


# --- srt ---

def test_srt_uses_comma_for_milliseconds_and_numbers_blocks():
    data = _data([
        {"start_time": 0, "end_time": 1500, "text": "hi", "additions": {"speaker": "1"}},
        {"start_time": 1500, "end_time": 2800, "text": "there"},
    ])
    out = render(data, fmt="srt")
    assert out == (
        "1\n00:00:00,000 --> 00:00:01,500\nSpeaker 1: hi\n"
        "\n"
        "2\n00:00:01,500 --> 00:00:02,800\nthere\n"
    )


def test_srt_empty_utterances_produces_empty_string():
    assert render(_data([]), fmt="srt") == ""


# --- vtt ---

def test_vtt_starts_with_webvtt_header():
    data = _data([
        {"start_time": 0, "end_time": 1500, "text": "hi", "speaker": "A"},
    ])
    out = render(data, fmt="vtt")
    assert out.startswith("WEBVTT\n\n")
    assert "00:00:00.000 --> 00:00:01.500" in out
    assert "Speaker A: hi" in out


def test_vtt_uses_dot_for_milliseconds():
    data = _data([
        {"start_time": 65_321, "end_time": 70_999, "text": "x"},
    ])
    out = render(data, fmt="vtt")
    assert "00:01:05.321 --> 00:01:10.999" in out


def test_vtt_empty_utterances_still_writes_header():
    out = render(_data([]), fmt="vtt")
    assert out == "WEBVTT\n"


# --- raw-json ---

def test_raw_json_round_trips_full_data_unicode_safe():
    data = _data(
        [{"start_time": 0, "end_time": 1, "text": "中文测试", "speaker": "1"}],
        duration=1234,
    )
    out = render(data, fmt="raw-json")
    parsed = json.loads(out)
    assert parsed == data
    # ensure_ascii=False -> CJK characters preserved literally
    assert "中文测试" in out


def test_raw_json_indented_for_readability():
    out = render({"k": 1}, fmt="raw-json")
    assert "\n  " in out  # 2-space indent


# --- json (project-canonical structured) ---

def _full_data():
    return {
        "audio_info": {"duration": 3_600_000},
        "result": {
            "text": "你好我们今天聊一下",
            "utterances": [
                {
                    "start_time": 0,
                    "end_time": 1500,
                    "text": "你好我们",
                    "additions": {"speaker": "1"},
                    "words": [
                        {"start_time": 0, "end_time": 200, "text": "你"},
                        {"start_time": 200, "end_time": 400, "text": "好"},
                    ],
                },
                {
                    "start_time": 1500,
                    "end_time": 2800,
                    "text": "今天聊一下",
                    "additions": {"speaker": "2"},
                    "words": [],
                },
            ],
        },
    }


def test_json_top_level_schema_request_id_model():
    out = json.loads(render(
        _full_data(), fmt="json",
        meta={"request_id": "rid-1", "cny_per_hour": 0.8, "audio_format": "m4a"},
    ))
    assert out["schema"] == "bytedance-asr-cli/v1"
    assert out["request_id"] == "rid-1"
    assert out["model"] == {"name": "bigmodel", "resource_id": "volc.seedasr.auc"}


def test_json_audio_section():
    out = json.loads(render(
        _full_data(), fmt="json",
        meta={"audio_format": "m4a", "audio_filename": "meeting.m4a", "cny_per_hour": 0.8},
    ))
    assert out["audio"] == {
        "filename": "meeting.m4a",
        "duration_ms": 3_600_000,
        "format": "m4a",
    }


def test_json_audio_filename_null_when_meta_missing():
    out = json.loads(render(_full_data(), fmt="json"))
    assert out["audio"]["filename"] is None


def test_json_cost_calculated_from_duration_and_rate():
    out = json.loads(render(
        _full_data(), fmt="json",
        meta={"cny_per_hour": 0.8},
    ))
    # 1 hour @ 0.8 = 0.8000
    assert out["cost"] == {"cny_per_hour": 0.8, "cny": 0.8}


def test_json_cost_null_when_no_duration():
    data = {"result": {"text": "x", "utterances": []}}
    out = json.loads(render(data, fmt="json", meta={"cny_per_hour": 0.8}))
    assert out["cost"] == {"cny_per_hour": 0.8, "cny": None}
    assert out["audio"]["duration_ms"] is None


def test_json_cost_null_when_no_rate():
    out = json.loads(render(_full_data(), fmt="json", meta={}))
    assert out["cost"] == {"cny_per_hour": None, "cny": None}


def test_json_meta_optional_request_id_and_audio_fields_default_null():
    out = json.loads(render(_full_data(), fmt="json"))
    assert out["request_id"] is None
    assert out["audio"]["format"] is None
    assert out["audio"]["filename"] is None


def test_json_transcript_sentences_use_ms_field_names():
    out = json.loads(render(
        _full_data(), fmt="json", meta={"cny_per_hour": 0.8},
    ))
    sent = out["transcript"]["sentences"][0]
    assert sent["start_ms"] == 0
    assert sent["end_ms"] == 1500
    assert sent["speaker"] == "1"
    assert sent["text"] == "你好我们"
    assert sent["words"] == [
        {"start_ms": 0, "end_ms": 200, "text": "你"},
        {"start_ms": 200, "end_ms": 400, "text": "好"},
    ]


def test_json_transcript_full_text_preserved():
    out = json.loads(render(_full_data(), fmt="json"))
    assert out["transcript"]["text"] == "你好我们今天聊一下"


def test_json_speaker_null_when_not_present():
    data = {"result": {"text": "x", "utterances": [
        {"start_time": 0, "end_time": 1, "text": "x"}
    ]}}
    out = json.loads(render(data, fmt="json"))
    assert out["transcript"]["sentences"][0]["speaker"] is None


def test_json_empty_utterances_yields_empty_sentences_list():
    data = {"result": {"text": "fallback", "utterances": []}}
    out = json.loads(render(data, fmt="json"))
    assert out["transcript"]["sentences"] == []
    assert out["transcript"]["text"] == "fallback"
