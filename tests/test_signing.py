"""V4 presign — deterministic, no network."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

from bytedance_asr.tos import presign

AK = "AKLT-test-access-key"
SK = "test-secret-key"
REGION = "cn-hongkong"
URL = f"https://my-bucket.tos-{REGION}.volces.com/bytedance-asr/abc.m4a"
FIXED = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)


def test_presign_is_deterministic():
    a = presign("PUT", URL, AK, SK, REGION, expires=300, now=FIXED)
    b = presign("PUT", URL, AK, SK, REGION, expires=300, now=FIXED)
    assert a == b


def test_presign_changes_with_time():
    later = datetime(2026, 1, 2, 3, 4, 6, tzinfo=timezone.utc)
    a = presign("PUT", URL, AK, SK, REGION, expires=300, now=FIXED)
    b = presign("PUT", URL, AK, SK, REGION, expires=300, now=later)
    assert a != b


def test_presign_changes_with_method():
    put = presign("PUT", URL, AK, SK, REGION, expires=300, now=FIXED)
    get = presign("GET", URL, AK, SK, REGION, expires=300, now=FIXED)
    assert put != get


def test_presign_query_params_present_and_signed():
    url = presign("PUT", URL, AK, SK, REGION, expires=300, now=FIXED)
    parsed = urlparse(url)
    qs = parse_qs(parsed.query)
    assert qs["X-Tos-Algorithm"] == ["TOS4-HMAC-SHA256"]
    assert qs["X-Tos-Credential"] == [f"{AK}/20260102/{REGION}/tos/request"]
    assert qs["X-Tos-Date"] == ["20260102T030405Z"]
    assert qs["X-Tos-Expires"] == ["300"]
    assert qs["X-Tos-SignedHeaders"] == ["host"]
    assert re.fullmatch(r"[0-9a-f]{64}", qs["X-Tos-Signature"][0])


def test_presign_path_and_host_preserved():
    url = presign("GET", URL, AK, SK, REGION, expires=3600, now=FIXED)
    parsed = urlparse(url)
    assert parsed.scheme == "https"
    assert parsed.hostname == f"my-bucket.tos-{REGION}.volces.com"
    assert parsed.path == "/bytedance-asr/abc.m4a"
