"""ByteDance Doubao Seed-ASR 2.0 - submit + poll.

API docs: https://www.volcengine.com/docs/6561/1354868
Endpoint: https://openspeech.bytedance.com/api/v3/auc/bigmodel/{submit,query}
Resource-Id: volc.seedasr.auc
Auth: x-api-key (single API key, NEW console at /speech/new/)
"""
from __future__ import annotations

import time
import uuid
from typing import Any, Callable

import requests

from bytedance_asr import log
from bytedance_asr.config import Config

SUBMIT_URL = "https://openspeech.bytedance.com/api/v3/auc/bigmodel/submit"
QUERY_URL = "https://openspeech.bytedance.com/api/v3/auc/bigmodel/query"
RESOURCE_ID = "volc.seedasr.auc"

STATUS_SUCCESS = "20000000"
STATUS_IN_PROGRESS = "20000001"
STATUS_QUEUED = "20000002"
STATUS_SILENT = "20000003"

PROGRESS_STATUSES = {
    STATUS_IN_PROGRESS: "in_progress",
    STATUS_QUEUED: "queued",
}


class AsrError(Exception):
    """A failure during upload / submit / poll. Captured & logged at CLI layer."""

    def __init__(self, stage: str, message: str, *, request_id: str | None = None):
        super().__init__(message)
        self.stage = stage
        self.message = message
        self.request_id = request_id


def _headers(cfg: Config, request_id: str, *, sequence: int | None = -1) -> dict[str, str]:
    h = {
        "Content-Type": "application/json",
        "x-api-key": cfg.api_key,
        "X-Api-Resource-Id": RESOURCE_ID,
        "X-Api-Request-Id": request_id,
    }
    if sequence is not None:
        h["X-Api-Sequence"] = str(sequence)
    return h


def submit(cfg: Config, audio_url: str, fmt: str, *, speakers: bool = True) -> str:
    """Submit a transcription task. Returns request_id used for polling.

    Raises AsrError(stage="submit", request_id=...) on failure — request_id is
    set even on failure so the caller can resume.

    Note: network-retry attempts reuse the same request_id. We rely on Doubao
    treating duplicate (request_id, audio_url) tuples idempotently — if the
    first attempt actually reached the server but the response was lost, the
    retry should land on the same task.
    """
    request_id = str(uuid.uuid4())
    body = {
        "user": {"uid": "bytedance-asr-cli"},
        "audio": {"url": audio_url, "format": fmt},
        "request": {
            "model_name": "bigmodel",
            "enable_itn": True,
            "enable_punc": True,
            "enable_ddc": True,
            "show_utterances": True,
            "enable_speaker_info": speakers,
        },
    }

    max_retries = 3
    for attempt in range(max_retries):
        try:
            resp = requests.post(
                SUBMIT_URL, headers=_headers(cfg, request_id), json=body, timeout=30,
            )
        except requests.RequestException as exc:
            # Covers ConnectionError, Timeout, ChunkedEncodingError, SSLError, etc.
            if attempt < max_retries - 1:
                wait = 2 ** (attempt + 1)
                log.log(
                    f"submit network error (attempt {attempt + 1}/{max_retries}), "
                    f"retry in {wait}s: {exc}"
                )
                time.sleep(wait)
                continue
            raise AsrError(
                "submit",
                f"network error after {max_retries} attempts: {exc}",
                request_id=request_id,
            )

        status = resp.headers.get("X-Api-Status-Code", "")
        if status != STATUS_SUCCESS:
            message = resp.headers.get("X-Api-Message", "")
            body_snippet = (resp.text or "")[:300]
            raise AsrError(
                "submit",
                f"API rejected: status={status} message={message!r} body={body_snippet!r}",
                request_id=request_id,
            )
        return request_id

    raise AssertionError("unreachable")


ProgressCb = Callable[[int, str], None]


def poll(
    cfg: Config,
    request_id: str,
    *,
    timeout: int = 600,
    interval: int = 3,
    on_progress: ProgressCb | None = None,
) -> dict[str, Any]:
    """Poll until done. Returns full JSON dict on success, or `{"result": ...}`
    with empty utterances on STATUS_SILENT.

    `timeout` is a real wall-clock budget (uses time.monotonic), so request
    latency and back-off sleeps both count against it.

    Raises AsrError(stage="poll", request_id=...) on hard failures or timeout.
    """
    headers = _headers(cfg, request_id, sequence=None)
    started = time.monotonic()
    deadline = started + timeout
    net_errors = 0
    max_net_errors = 3
    last_status: str | None = None

    def _remaining() -> float:
        return max(0.0, deadline - time.monotonic())

    def _elapsed_int() -> int:
        return int(time.monotonic() - started)

    while time.monotonic() < deadline:
        try:
            resp = requests.post(
                QUERY_URL, headers=headers, json={},
                # cap request timeout by remaining budget
                timeout=min(30.0, max(1.0, _remaining())),
            )
        except requests.RequestException as exc:
            # Covers ConnectionError, Timeout, ChunkedEncodingError, SSLError, etc.
            net_errors += 1
            if net_errors >= max_net_errors:
                raise AsrError(
                    "poll",
                    f"{max_net_errors} consecutive network errors: {exc}",
                    request_id=request_id,
                )
            wait = min(2 ** net_errors, _remaining())
            log.log(
                f"poll network error ({net_errors}/{max_net_errors}), "
                f"retry in {wait:.1f}s: {exc}"
            )
            if wait > 0:
                time.sleep(wait)
            continue
        net_errors = 0

        status = resp.headers.get("X-Api-Status-Code", "")
        if status == STATUS_SUCCESS:
            try:
                return resp.json()
            except ValueError as exc:
                raise AsrError(
                    "poll",
                    f"server returned status=20000000 but body is not valid JSON: "
                    f"{exc}; body={(resp.text or '')[:300]!r}",
                    request_id=request_id,
                )
        if status in PROGRESS_STATUSES:
            elapsed = _elapsed_int()
            if status != last_status:
                log.log(
                    f"poll: state={PROGRESS_STATUSES[status]} "
                    f"request_id={request_id} elapsed={elapsed}s"
                )
                last_status = status
            if on_progress is not None:
                on_progress(elapsed, status)
            sleep_for = min(interval, _remaining())
            if sleep_for > 0:
                time.sleep(sleep_for)
            continue
        if status == STATUS_SILENT:
            log.log(f"poll: silent audio, no transcript. request_id={request_id}")
            return {"result": {"text": "", "utterances": []}}

        message = resp.headers.get("X-Api-Message", "")
        body_snippet = (resp.text or "")[:300]
        raise AsrError(
            "poll",
            f"API failure: status={status} message={message!r} body={body_snippet!r}",
            request_id=request_id,
        )

    raise AsrError(
        "poll",
        f"timeout after {timeout}s wall-clock",
        request_id=request_id,
    )


def auth_probe(cfg: Config) -> tuple[bool, str]:
    """Send a dummy query to validate credentials. Returns (ok, message).

    Strategy: a bogus request_id legitimately can't be found, so the server
    will respond with some status. We treat the response as "auth OK" *unless*
    the status code or message indicates an auth-layer rejection
    (`4040000* invalid api key`, 401/403 family, or text matching common
    auth-failure phrasing).
    """
    try:
        resp = requests.post(
            QUERY_URL,
            headers=_headers(cfg, str(uuid.uuid4()), sequence=None),
            json={},
            timeout=15,
        )
    except requests.RequestException as exc:
        return False, f"network error: {exc}"

    status = resp.headers.get("X-Api-Status-Code", "")
    message = resp.headers.get("X-Api-Message", "")
    if not status:
        return False, f"no X-Api-Status-Code in response (HTTP {resp.status_code})"

    if _looks_like_auth_failure(status, message):
        return False, f"auth rejected: {status} {message}".strip()
    return True, f"{status} {message}".strip()


_AUTH_FAIL_TEXT = ("invalid api key", "unauthorized", "forbidden", "access denied")


def _looks_like_auth_failure(status: str, message: str) -> bool:
    # Doubao returns 4040000* for invalid api key (per README troubleshooting
    # and observed behavior). 401xxx / 403xxx are HTTP-style auth failures.
    if status.startswith("40400") or status.startswith("401") or status.startswith("403"):
        return True
    msg_low = (message or "").lower()
    return any(kw in msg_low for kw in _AUTH_FAIL_TEXT)
