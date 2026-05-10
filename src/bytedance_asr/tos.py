"""Volcengine TOS V4 presigned URL upload + GC - no SDK, just stdlib + requests.

TOS does NOT support sub-day object TTL natively (lifecycle minimum is Days=1,
no per-object expiry header). So this module does two things:

1. Names every uploaded object with a fixed filename prefix
   `bytedance-asr-cli-<YYYYMMDDHHMMSS>-<uuid>.<ext>` under the user-configured
   `tos.key_prefix`. This makes our objects identifiable by name alone.

2. Provides:
   - `safe_delete()` for the immediate-cleanup-after-transcribe path
   - `gc()` as a sweep that LISTs only `<key_prefix>bytedance-asr-cli-` and
     deletes anything older than `TTL_SECONDS` whose basename matches the
     uuid-timestamp pattern (defence in depth).

Because both LIST prefix and basename pattern are restricted, GC can never
touch unrelated objects in the bucket — even when key_prefix is empty.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlparse

import requests

from bytedance_asr import log
from bytedance_asr.api import AsrError
from bytedance_asr.config import Config

MIME_MAP = {
    "m4a": "audio/mp4",
    "mp3": "audio/mpeg",
    "mp4": "audio/mp4",
    "wav": "audio/wav",
    "ogg": "audio/ogg",
    "flac": "audio/flac",
}

# How long an uploaded audio is allowed to live before GC sweeps it. Also used
# as the presigned GET URL expiry so the URL never outlives the object.
TTL_SECONDS = 3 * 60 * 60  # 3h

# Fixed filename prefix that identifies CLI-uploaded objects. Combined with
# the user's `tos.key_prefix` it forms the LIST scope for GC.
NAME_PREFIX = "bytedance-asr-cli-"

# Strict basename pattern: NAME_PREFIX + 14-digit timestamp + uuid4 + ext.
# GC requires both the LIST prefix AND this pattern to match before deleting.
NAME_RE = re.compile(
    r"^bytedance-asr-cli-\d{14}-"
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    r"\.[a-z0-9]+$"
)


def _sign(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def presign(
    method: str,
    url: str,
    access_key: str,
    secret_key: str,
    region: str,
    expires: int = 3600,
    *,
    extra_query: dict[str, str] | None = None,
    now: datetime | None = None,
) -> str:
    """Generate a TOS V4 presigned URL (query-string auth)."""
    parsed = urlparse(url)
    now = now or datetime.now(timezone.utc)
    date_stamp = now.strftime("%Y%m%d")
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    credential_scope = f"{date_stamp}/{region}/tos/request"
    signed_headers = "host"
    canonical_headers = f"host:{parsed.hostname}\n"

    sig_params = {
        "X-Tos-Algorithm": "TOS4-HMAC-SHA256",
        "X-Tos-Credential": f"{access_key}/{credential_scope}",
        "X-Tos-Date": amz_date,
        "X-Tos-Expires": str(expires),
        "X-Tos-SignedHeaders": signed_headers,
    }
    all_params: dict[str, str] = {**(extra_query or {}), **sig_params}
    canonical_qs = "&".join(
        f"{quote(k, safe='')}={quote(v, safe='')}"
        for k, v in sorted(all_params.items())
    )

    canonical_request = "\n".join([
        method,
        quote(parsed.path or "/", safe="/"),
        canonical_qs,
        canonical_headers,
        signed_headers,
        "UNSIGNED-PAYLOAD",
    ])

    string_to_sign = "\n".join([
        "TOS4-HMAC-SHA256",
        amz_date,
        credential_scope,
        hashlib.sha256(canonical_request.encode()).hexdigest(),
    ])

    signing_key = _sign(
        _sign(_sign(_sign(secret_key.encode("utf-8"), date_stamp), region), "tos"),
        "request",
    )
    signature = hmac.new(
        signing_key, string_to_sign.encode("utf-8"), hashlib.sha256
    ).hexdigest()

    return (
        f"{parsed.scheme}://{parsed.hostname}{parsed.path or '/'}"
        f"?{canonical_qs}&X-Tos-Signature={signature}"
    )


def _user_prefix(cfg: Config) -> str:
    """Normalise user prefix: empty stays empty, anything else ends with '/'."""
    p = (cfg.tos_key_prefix or "").strip().strip("/")
    return f"{p}/" if p else ""


def list_prefix(cfg: Config) -> str:
    """Full LIST prefix used by GC. Always ends in NAME_PREFIX."""
    return _user_prefix(cfg) + NAME_PREFIX


def _make_key(cfg: Config, fmt: str) -> str:
    ts = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    return f"{list_prefix(cfg)}{ts}-{uuid.uuid4()}.{fmt}"


def _bucket_url(cfg: Config, key: str = "") -> str:
    return f"https://{cfg.tos_bucket}.tos-{cfg.tos_region}.volces.com/{key}"


def is_our_object(key: str) -> bool:
    """True iff `key`'s basename matches the strict NAME_RE pattern."""
    basename = key.rsplit("/", 1)[-1]
    return bool(NAME_RE.match(basename))


def upload(file_path: Path, fmt: str, cfg: Config) -> tuple[str, str]:
    """Upload a local file to TOS. Returns (presigned_get_url, object_key).

    The GET URL is valid for TTL_SECONDS so it never outlives the object.
    Raises AsrError(stage="upload") on failure.
    """
    object_key = _make_key(cfg, fmt)
    raw_url = _bucket_url(cfg, object_key)
    content_type = MIME_MAP.get(fmt, "application/octet-stream")
    size = file_path.stat().st_size

    log.log(
        f"upload start: bucket={cfg.tos_bucket} region={cfg.tos_region} "
        f"object={object_key} size={size}B content_type={content_type}"
    )

    put_url = presign(
        "PUT", raw_url, cfg.access_key_id, cfg.secret_access_key, cfg.tos_region,
        expires=300,
    )

    started = time.time()
    max_retries = 3
    for attempt in range(max_retries):
        try:
            with open(file_path, "rb") as fh:
                resp = requests.put(
                    put_url,
                    data=fh,
                    headers={"Content-Type": content_type},
                    timeout=120,
                )
            if resp.status_code not in (200, 201):
                raise AsrError(
                    "upload",
                    f"TOS rejected upload: http={resp.status_code} "
                    f"body={(resp.text or '')[:300]!r}",
                )
            elapsed = time.time() - started
            log.log(
                f"upload OK: object={object_key} size={size}B elapsed={elapsed:.1f}s"
            )
            break
        except requests.RequestException as exc:
            # Covers SSLError, ConnectionError, Timeout, ChunkedEncodingError, etc.
            if attempt < max_retries - 1:
                wait = 2 ** (attempt + 1)
                log.log(
                    f"upload network error (attempt {attempt + 1}/{max_retries}), "
                    f"retry in {wait}s: {exc}"
                )
                time.sleep(wait)
            else:
                raise AsrError(
                    "upload",
                    f"TOS upload failed after {max_retries} attempts: {exc}",
                )

    get_url = presign(
        "GET", raw_url, cfg.access_key_id, cfg.secret_access_key, cfg.tos_region,
        expires=TTL_SECONDS,
    )
    return get_url, object_key


def _parse_iso8601(ts: str) -> float:
    if ts.endswith("Z"):
        ts = ts[:-1] + "+00:00"
    return datetime.fromisoformat(ts).timestamp()


def _parse_list_response(body: str) -> list[tuple[str, float]]:
    """Parse a TOS ListObjectsV2 response. TOS returns JSON by default.

    Shape (verified empirically against tos-cn-beijing.volces.com):
        {"Name": ..., "Prefix": ..., "KeyCount": N, "MaxKeys": M,
         "IsTruncated": bool, "Contents": [
           {"Key": "...", "LastModified": "2026-05-10T07:23:15.000Z", ...},
         ]}

    Raises ValueError (or its subclass JSONDecodeError) on invalid JSON or
    unexpected top-level shape. Caller should wrap as AsrError.
    """
    data = json.loads(body)
    if not isinstance(data, dict):
        raise ValueError(
            f"expected JSON object at top level, got {type(data).__name__}"
        )
    contents = data.get("Contents") or []
    if not isinstance(contents, list):
        raise ValueError(
            f"expected 'Contents' to be a list, got {type(contents).__name__}"
        )
    out: list[tuple[str, float]] = []
    for item in contents:
        if not isinstance(item, dict):
            continue
        key = item.get("Key")
        lm = item.get("LastModified")
        if not (key and lm and isinstance(key, str) and isinstance(lm, str)):
            continue
        try:
            out.append((key, _parse_iso8601(lm)))
        except (ValueError, AttributeError) as exc:
            log.log(f"gc: skipping malformed LastModified for {key!r}: {lm!r} ({exc})")
            continue
    return out


def _list_response_is_truncated(body: str) -> bool:
    try:
        data = json.loads(body)
    except (json.JSONDecodeError, ValueError):
        return False
    if not isinstance(data, dict):
        return False
    return bool(data.get("IsTruncated"))


def list_objects(
    cfg: Config,
    prefix: str,
    *,
    max_keys: int = 1000,
) -> list[tuple[str, float]]:
    """LIST objects under `prefix`. Returns [(key, last_modified_epoch)].

    Currently single-page only (max_keys cap = 1000). On truncation a warning
    is logged and the unseen tail is left for the next sweep / bucket lifecycle.
    """
    raw_url = _bucket_url(cfg)
    extra = {"list-type": "2", "prefix": prefix, "max-keys": str(max_keys)}
    signed = presign(
        "GET", raw_url, cfg.access_key_id, cfg.secret_access_key, cfg.tos_region,
        expires=120, extra_query=extra,
    )
    try:
        resp = requests.get(signed, timeout=30)
    except requests.RequestException as exc:
        raise AsrError("gc", f"TOS list network error: {exc}")
    if resp.status_code != 200:
        raise AsrError(
            "gc",
            f"TOS list failed: http={resp.status_code} body={(resp.text or '')[:300]!r}",
        )
    body = resp.text or ""
    try:
        rows = _parse_list_response(body)
    except (json.JSONDecodeError, ValueError) as exc:
        raise AsrError(
            "gc",
            f"TOS list returned invalid body (not JSON): {exc}; body={body[:300]!r}",
        )
    if _list_response_is_truncated(body):
        log.log(
            f"gc: list truncated at max_keys={max_keys}; some old objects "
            "may be missed this sweep (configure a TOS lifecycle rule for backstop)"
        )
    return rows


def delete_object(cfg: Config, key: str) -> None:
    """DELETE a single object. 404 is treated as success (already gone)."""
    raw_url = _bucket_url(cfg, key)
    signed = presign(
        "DELETE", raw_url, cfg.access_key_id, cfg.secret_access_key, cfg.tos_region,
        expires=120,
    )
    try:
        resp = requests.delete(signed, timeout=30)
    except requests.RequestException as exc:
        raise AsrError("gc", f"TOS delete network error for {key}: {exc}")
    if resp.status_code not in (204, 200, 404):
        raise AsrError(
            "gc",
            f"TOS delete failed for {key}: http={resp.status_code} "
            f"body={(resp.text or '')[:300]!r}",
        )


def safe_delete(cfg: Config, key: str) -> bool:
    """Best-effort delete: log on failure, never raise. Used in transcribe's
    finally block so cleanup must NOT mask or override the business outcome.
    """
    try:
        delete_object(cfg, key)
        log.log(f"deleted: object={key}")
        return True
    except Exception as exc:  # noqa: BLE001 — explicit best-effort net
        log.log(f"delete failed: object={key} error={exc}")
        return False


def select_expired(
    objects: list[tuple[str, float]],
    *,
    ttl_seconds: int,
    now: float | None = None,
) -> list[str]:
    """Pure helper: pick keys whose mtime is older than ttl_seconds."""
    cutoff = (now if now is not None else time.time()) - ttl_seconds
    return [key for key, mtime in objects if mtime < cutoff]


def gc(cfg: Config, *, ttl_seconds: int = TTL_SECONDS, force: bool = False) -> int:
    """Delete CLI-uploaded objects older than ttl_seconds.

    Two safety filters:
      - LIST scope = `<key_prefix>bytedance-asr-cli-` (filename-prefix LIST)
      - basename must match NAME_RE (uuid + 14-digit timestamp + ext)
    GC is a no-op when `cfg.gc_enabled` is False unless `force=True`
    (the manual `bytedance-asr gc` command sets force).
    """
    if not cfg.gc_enabled and not force:
        log.log("gc: disabled in config (set [gc].enabled = true to enable)")
        return 0

    started = time.time()
    prefix = list_prefix(cfg)
    objects = list_objects(cfg, prefix)
    candidates = [(k, m) for k, m in objects if is_our_object(k)]
    expired = select_expired(candidates, ttl_seconds=ttl_seconds)

    if not objects:
        log.log(f"gc: prefix={prefix!r} no objects")
        return 0
    if not expired:
        log.log(
            f"gc: prefix={prefix!r} kept={len(candidates)} expired=0 "
            f"ttl={ttl_seconds}s"
        )
        return 0

    deleted = 0
    for key in expired:
        try:
            delete_object(cfg, key)
            deleted += 1
        except AsrError as exc:
            log.log(f"gc: delete failed for {key}: {exc.message}")

    elapsed = time.time() - started
    log.log(
        f"gc: prefix={prefix!r} kept={len(candidates) - deleted} deleted={deleted} "
        f"ttl={ttl_seconds}s elapsed={elapsed:.1f}s"
    )
    return deleted
