"""bytedance-asr CLI entry point.

Subcommands:
  init        - write the config template at ~/.bytedance_asr_cli/config.toml
  status      - show config presence + auth probe + version
  transcribe  - upload (if needed) + submit + poll until done
  resume      - poll an existing request_id (use this after a timeout)
  gc          - sweep CLI-uploaded TOS objects older than 3h
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

from bytedance_asr import __version__, api, config, formatters, log, tos

FORMAT_MAP = {
    ".m4a": "m4a",
    ".mp3": "mp3",
    ".mp4": "mp4",
    ".wav": "wav",
    ".ogg": "ogg",
    ".flac": "flac",
}

EXIT_OK = 0
EXIT_UNHEALTHY = 1
EXIT_USAGE = 2
EXIT_ASR_ERROR = 3

AUDIO_FORMATS = sorted(set(FORMAT_MAP.values()))


def _detect_format(path_or_url: str, override: str | None) -> str:
    if override:
        fmt = override.lower().lstrip(".")
        if fmt not in AUDIO_FORMATS:
            log.log(
                f"FAILED stage=usage error=unknown --audio-format value {override!r}; "
                f"choose one of {AUDIO_FORMATS}"
            )
            sys.exit(EXIT_USAGE)
        return fmt
    if path_or_url.startswith(("http://", "https://")):
        ext = os.path.splitext(urlparse(path_or_url).path)[1].lower()
    else:
        ext = os.path.splitext(path_or_url)[1].lower()
    fmt = FORMAT_MAP.get(ext)
    if not fmt:
        log.log(
            f"FAILED stage=usage error=cannot detect audio format from {path_or_url!r}; "
            f"pass --audio-format <{('|').join(AUDIO_FORMATS)}>"
        )
        sys.exit(EXIT_USAGE)
    return fmt


def cmd_init(args: argparse.Namespace) -> int:
    existed = config.CONFIG_PATH.exists()
    path = config.init_template(force=args.force)
    if existed and not args.force:
        log.log(f"config already exists, leaving as-is: {path}")
        log.log("use --force to overwrite with the template")
        return EXIT_OK
    log.log(f"wrote config template: {path}")
    log.log("edit it and fill in your credentials, then run `bytedance-asr status`")
    return EXIT_OK


def cmd_status(_: argparse.Namespace) -> int:
    log.log(f"version={__version__} config={config.CONFIG_PATH}")
    if not config.CONFIG_PATH.exists():
        log.log("status: FAIL config not found - run `bytedance-asr init`")
        return EXIT_UNHEALTHY
    try:
        cfg = config.load()
    except config.ConfigError as exc:
        log.log(f"status: FAIL {exc}")
        return EXIT_UNHEALTHY
    log.log(
        f"bucket={cfg.tos_bucket} region={cfg.tos_region} "
        f"prefix={cfg.tos_key_prefix!r} gc_enabled={cfg.gc_enabled} "
        f"rate={cfg.cny_per_hour}CNY/h"
    )
    ok, msg = api.auth_probe(cfg)
    if ok:
        log.log(f"status: OK API reachable (probe: {msg})")
        return EXIT_OK
    log.log(f"status: FAIL API probe failed - {msg}")
    return EXIT_UNHEALTHY


def _resolve_audio(audio: str, fmt_override: str | None, cfg: config.Config) -> tuple[str, str, str | None]:
    """Return (audio_url, fmt, object_key). object_key is None for passthrough URLs."""
    fmt = _detect_format(audio, fmt_override)
    if audio.startswith(("http://", "https://")):
        log.log(f"audio: passthrough URL fmt={fmt}")
        return audio, fmt, None
    path = Path(audio)
    if not path.is_file():
        log.log(f"FAILED stage=usage error=file not found: {audio}")
        sys.exit(EXIT_USAGE)
    url, key = tos.upload(path, fmt, cfg)
    return url, fmt, key


DEFAULT_OUT_DIR = ".bytedance-asr"


def _resolve_output_path(args: argparse.Namespace, request_id: str) -> Path:
    """Pick the output file path. CLI never writes results to stdout."""
    if args.out:
        return Path(args.out).resolve()
    ext = formatters.EXT[args.format]
    return (Path.cwd() / DEFAULT_OUT_DIR / f"{request_id}.{ext}").resolve()


def _write_output(text: str, out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8")
    log.log(f"wrote output: {out_path} ({len(text)} chars)")


def _summarise(data: dict, cfg: config.Config) -> str:
    result = data.get("result") or {}
    text = result.get("text") or ""
    utterances = result.get("utterances") or []
    audio_info = data.get("audio_info") or {}
    duration_ms = audio_info.get("duration")
    parts = [f"chars={len(text)}", f"utterances={len(utterances)}"]
    if duration_ms is not None:
        parts.append(f"audio_duration={duration_ms}ms")
        hours = duration_ms / 1000 / 3600
        cost = hours * cfg.cny_per_hour
        parts.append(f"cost={cost:.4f}CNY @{cfg.cny_per_hour}CNY/h")
    return " ".join(parts)


def _audio_filename(audio_input: str) -> str | None:
    """Best-effort basename of the input — URL path tail or local file name."""
    if audio_input.startswith(("http://", "https://")):
        path = urlparse(audio_input).path
        if not path or path == "/":
            return None
        return os.path.basename(path) or None
    return os.path.basename(audio_input) or None


def _poll_render_write(
    cfg: config.Config,
    request_id: str,
    args: argparse.Namespace,
    *,
    started: float,
    audio_format: str | None = None,
    audio_filename: str | None = None,
) -> int:
    def on_progress(elapsed: int, _status: str) -> None:
        log.progress(f"polling elapsed={elapsed}s request_id={request_id}")

    try:
        data = api.poll(cfg, request_id, timeout=args.timeout, on_progress=on_progress)
    except api.AsrError as exc:
        log.newline()
        log.log(
            f"FAILED stage={exc.stage} request_id={exc.request_id} "
            f"error={exc.message}"
        )
        if exc.request_id and exc.stage == "poll":
            log.log(
                f"server-side task may still be running; resume with: "
                f"bytedance-asr resume {exc.request_id}"
            )
        return EXIT_ASR_ERROR

    log.newline()
    elapsed = time.time() - started
    log.log(
        f"done: request_id={request_id} elapsed={elapsed:.1f}s {_summarise(data, cfg)}"
    )

    meta = {
        "request_id": request_id,
        "audio_format": audio_format,
        "audio_filename": audio_filename,
        "cny_per_hour": cfg.cny_per_hour,
    }
    text = formatters.render(data, fmt=args.format, meta=meta)
    out_path = _resolve_output_path(args, request_id)
    _write_output(text, out_path)
    return EXIT_OK


def cmd_transcribe(args: argparse.Namespace) -> int:
    cfg = config.load_or_die()
    started = time.time()
    log.log(
        f"transcribe start: audio={args.audio!r} no_speakers={args.no_speakers} "
        f"format={args.format} timeout={args.timeout}s"
    )

    is_local = not args.audio.startswith(("http://", "https://"))
    # Fail fast on missing local file BEFORE running GC — we shouldn't waste
    # a TOS LIST + DELETE round-trip just to tell the user they typo'd a path.
    if is_local and not Path(args.audio).is_file():
        log.log(f"FAILED stage=usage error=file not found: {args.audio}")
        return EXIT_USAGE

    object_key: str | None = None
    try:
        # Lazy GC sweep before we add another object. Safe even with empty
        # key_prefix because LIST scope + basename pattern restrict deletes.
        if is_local and cfg.gc_enabled:
            try:
                tos.gc(cfg)
            except api.AsrError as exc:
                log.log(f"gc skipped: {exc.message}")

        try:
            audio_url, fmt, object_key = _resolve_audio(args.audio, args.fmt, cfg)
        except api.AsrError as exc:
            log.log(f"FAILED stage={exc.stage} error={exc.message}")
            return EXIT_ASR_ERROR

        log.log(f"submit: fmt={fmt} speakers={not args.no_speakers}")
        try:
            request_id = api.submit(cfg, audio_url, fmt, speakers=not args.no_speakers)
        except api.AsrError as exc:
            log.log(
                f"FAILED stage={exc.stage} request_id={exc.request_id} "
                f"error={exc.message}"
            )
            return EXIT_ASR_ERROR

        log.log(f"submitted: request_id={request_id}")
        return _poll_render_write(
            cfg, request_id, args,
            started=started,
            audio_format=fmt,
            audio_filename=_audio_filename(args.audio),
        )
    finally:
        if object_key:
            tos.safe_delete(cfg, object_key)


def cmd_resume(args: argparse.Namespace) -> int:
    cfg = config.load_or_die()
    started = time.time()
    log.log(
        f"resume: request_id={args.request_id} format={args.format} "
        f"timeout={args.timeout}s"
    )
    return _poll_render_write(cfg, args.request_id, args, started=started)


def cmd_gc(_: argparse.Namespace) -> int:
    """Manually trigger GC. Bypasses [gc].enabled flag (force=True)."""
    cfg = config.load_or_die()
    try:
        tos.gc(cfg, force=True)
    except api.AsrError as exc:
        log.log(f"FAILED stage=gc error={exc.message}")
        return EXIT_ASR_ERROR
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="bytedance-asr",
        description="ByteDance Doubao Seed-ASR 2.0 (audio file -> text)",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="write the config template at ~/.bytedance_asr_cli/config.toml")
    p_init.add_argument("--force", action="store_true", help="overwrite an existing config")
    p_init.set_defaults(func=cmd_init)

    p_status = sub.add_parser("status", help="show config status and probe the API")
    p_status.set_defaults(func=cmd_status)

    p_tx = sub.add_parser("transcribe", help="transcribe an audio file or URL")
    p_tx.add_argument("audio", help="path to audio file (or http(s) URL)")
    p_tx.add_argument(
        "--audio-format", dest="fmt", choices=AUDIO_FORMATS,
        help="audio format (auto-detected from extension when omitted)",
    )
    p_tx.add_argument(
        "--format", choices=formatters.FORMATS, default="json",
        help="output format (default: json)",
    )
    p_tx.add_argument("--out", help=f"output file path (default: ./{DEFAULT_OUT_DIR}/<request_id>.<ext>)")
    p_tx.add_argument("--no-speakers", action="store_true", help="disable speaker diarization (enabled by default)")
    p_tx.add_argument("--timeout", type=int, default=600, help="max wait seconds (default: 600)")
    p_tx.set_defaults(func=cmd_transcribe)

    p_gc = sub.add_parser(
        "gc",
        help=f"delete CLI-uploaded TOS objects older than {tos.TTL_SECONDS // 3600}h",
    )
    p_gc.set_defaults(func=cmd_gc)

    p_re = sub.add_parser(
        "resume",
        help="resume polling an already-submitted request_id (use after a timeout)",
    )
    p_re.add_argument("request_id", help="the request_id printed by a previous transcribe call")
    p_re.add_argument(
        "--format", choices=formatters.FORMATS, default="json",
        help="output format (default: json)",
    )
    p_re.add_argument("--out", help=f"output file path (default: ./{DEFAULT_OUT_DIR}/<request_id>.<ext>)")
    p_re.add_argument("--timeout", type=int, default=600, help="max wait seconds (default: 600)")
    p_re.set_defaults(func=cmd_resume)

    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args) or 0


if __name__ == "__main__":
    sys.exit(main())
