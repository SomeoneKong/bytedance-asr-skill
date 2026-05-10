"""Render Doubao ASR JSON into one of: plain-text / json / raw-json / srt / vtt.

Format catalogue:
- plain-text — one utterance per line, "[start - end] [Speaker N: ]text",
               timestamps as HH:MM:SS.mmm
- json       — project-canonical structured output (versioned schema, snake_case,
               ms-suffixed timings, derived cost). See render_json().
- raw-json   — full Doubao API response, indent=2, ensure_ascii=False
- srt        — SubRip (timestamps with ',' for millis)
- vtt        — WebVTT (timestamps with '.' for millis, "WEBVTT" header)

The raw-json default extension is `.raw.json` so it never collides with `json`.
"""
from __future__ import annotations

import json
from typing import Any

FORMATS = ("plain-text", "json", "raw-json", "srt", "vtt")
EXT = {
    "plain-text": "txt",
    "json": "json",
    "raw-json": "raw.json",
    "srt": "srt",
    "vtt": "vtt",
}

SCHEMA_VERSION = "bytedance-asr-cli/v1"
MODEL_NAME = "bigmodel"
MODEL_RESOURCE_ID = "volc.seedasr.auc"


def _utterance_speaker(u: dict[str, Any]) -> Any:
    return u.get("speaker") or (u.get("additions") or {}).get("speaker")


def _ts(ms: int | None, *, sep: str = ".") -> str:
    """Milliseconds to HH:MM:SS<sep>mmm. None / negative -> 00:00:00<sep>000."""
    if ms is None or ms < 0:
        ms = 0
    total_s, milli = divmod(int(ms), 1000)
    h, rem = divmod(total_s, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{milli:03d}"


def _line(u: dict[str, Any]) -> tuple[int, int, str | None, str] | None:
    text = (u.get("text") or "").strip()
    if not text:
        return None
    return (
        u.get("start_time") or 0,
        u.get("end_time") or 0,
        _utterance_speaker(u),
        text,
    )


# --- plain-text / srt / vtt ---

def render_plain_text(utterances: list[dict[str, Any]], *, fallback: str = "") -> str:
    rows = [_line(u) for u in utterances]
    rows = [r for r in rows if r is not None]
    if not rows:
        return fallback
    out: list[str] = []
    for start, end, speaker, text in rows:
        prefix = f"Speaker {speaker}: " if speaker is not None else ""
        out.append(f"[{_ts(start)} - {_ts(end)}] {prefix}{text}")
    return "\n".join(out)


def render_srt(utterances: list[dict[str, Any]]) -> str:
    rows = [_line(u) for u in utterances]
    rows = [r for r in rows if r is not None]
    blocks: list[str] = []
    for i, (start, end, speaker, text) in enumerate(rows, start=1):
        body = f"Speaker {speaker}: {text}" if speaker is not None else text
        blocks.append(
            f"{i}\n{_ts(start, sep=',')} --> {_ts(end, sep=',')}\n{body}"
        )
    return ("\n\n".join(blocks) + "\n") if blocks else ""


def render_vtt(utterances: list[dict[str, Any]]) -> str:
    rows = [_line(u) for u in utterances]
    rows = [r for r in rows if r is not None]
    parts: list[str] = ["WEBVTT"]
    for start, end, speaker, text in rows:
        body = f"Speaker {speaker}: {text}" if speaker is not None else text
        parts.append(f"{_ts(start)} --> {_ts(end)}\n{body}")
    return "\n\n".join(parts) + "\n"


# --- project-canonical json ---

def _calc_cost(duration_ms: int | None, cny_per_hour: float | None) -> float | None:
    if duration_ms is None or cny_per_hour is None:
        return None
    return round((duration_ms / 1000 / 3600) * cny_per_hour, 4)


def _build_sentences(utterances: list[dict[str, Any]]) -> list[dict[str, Any]]:
    sentences: list[dict[str, Any]] = []
    for u in utterances:
        words = [
            {
                "start_ms": w.get("start_time", 0),
                "end_ms": w.get("end_time", 0),
                "text": w.get("text", ""),
            }
            for w in (u.get("words") or [])
        ]
        sentences.append({
            "start_ms": u.get("start_time", 0),
            "end_ms": u.get("end_time", 0),
            "speaker": _utterance_speaker(u),
            "text": (u.get("text") or "").strip(),
            "words": words,
        })
    return sentences


def render_json(data: dict[str, Any], *, meta: dict[str, Any] | None = None) -> str:
    """Project-canonical JSON. `meta` may carry: request_id, audio_format,
    cny_per_hour. Anything missing becomes null in the output.
    """
    meta = meta or {}
    duration_ms = (data.get("audio_info") or {}).get("duration")
    rate = meta.get("cny_per_hour")
    result = data.get("result") or {}

    out = {
        "schema": SCHEMA_VERSION,
        "request_id": meta.get("request_id"),
        "model": {"name": MODEL_NAME, "resource_id": MODEL_RESOURCE_ID},
        "audio": {
            "filename": meta.get("audio_filename"),
            "duration_ms": duration_ms,
            "format": meta.get("audio_format"),
        },
        "cost": {
            "cny_per_hour": rate,
            "cny": _calc_cost(duration_ms, rate),
        },
        "transcript": {
            "text": result.get("text", "") or "",
            "sentences": _build_sentences(result.get("utterances") or []),
        },
    }
    return json.dumps(out, ensure_ascii=False, indent=2)


# --- dispatch ---

def render(
    data: dict[str, Any],
    *,
    fmt: str = "plain-text",
    meta: dict[str, Any] | None = None,
) -> str:
    if fmt not in FORMATS:
        raise ValueError(f"unknown format: {fmt!r}; choose one of {FORMATS}")
    if fmt == "raw-json":
        return json.dumps(data, ensure_ascii=False, indent=2)
    if fmt == "json":
        return render_json(data, meta=meta)
    result = data.get("result") or {}
    utterances = result.get("utterances") or []
    fallback = result.get("text", "") or ""
    if fmt == "plain-text":
        return render_plain_text(utterances, fallback=fallback)
    if fmt == "srt":
        return render_srt(utterances)
    if fmt == "vtt":
        return render_vtt(utterances)
    raise AssertionError("unreachable")
