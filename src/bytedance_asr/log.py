"""Structured stderr logging for the CLI.

All operational events (uploads, submissions, polling, errors) go to stderr
with a `[bytedance-asr] ` prefix so they never pollute stdout (which is
reserved for future structured output and currently stays empty on success).
"""
from __future__ import annotations

import sys

PREFIX = "[bytedance-asr]"


def log(msg: str) -> None:
    print(f"{PREFIX} {msg}", file=sys.stderr, flush=True)


def progress(msg: str) -> None:
    """Overwrite-style progress line (no newline). Call newline() when done."""
    print(f"\r{PREFIX} {msg}", end="", file=sys.stderr, flush=True)


def newline() -> None:
    print("", file=sys.stderr, flush=True)
