"""GC pure-logic tests: presign extra_query, expiry filter, XML, naming safety."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

from bytedance_asr import config
from bytedance_asr.tos import (
    NAME_PREFIX,
    _parse_iso8601,
    _parse_list_response,
    is_our_object,
    list_prefix,
    presign,
    select_expired,
)

AK = "AKLT-test"
SK = "test-sk"
REGION = "cn-hongkong"
URL = f"https://my-bucket.tos-{REGION}.volces.com/"
FIXED = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)


# --- presign ---

def test_presign_with_extra_query_signs_them():
    url = presign(
        "GET", URL, AK, SK, REGION, expires=120, now=FIXED,
        extra_query={"list-type": "2", "prefix": "bytedance-asr-cli-"},
    )
    qs = parse_qs(urlparse(url).query)
    assert qs["list-type"] == ["2"]
    assert qs["prefix"] == ["bytedance-asr-cli-"]
    assert qs["X-Tos-Algorithm"] == ["TOS4-HMAC-SHA256"]
    assert re.fullmatch(r"[0-9a-f]{64}", qs["X-Tos-Signature"][0])


def test_presign_extra_query_changes_signature():
    a = presign("GET", URL, AK, SK, REGION, expires=120, now=FIXED)
    b = presign(
        "GET", URL, AK, SK, REGION, expires=120, now=FIXED,
        extra_query={"prefix": "x/"},
    )
    sig_a = parse_qs(urlparse(a).query)["X-Tos-Signature"][0]
    sig_b = parse_qs(urlparse(b).query)["X-Tos-Signature"][0]
    assert sig_a != sig_b


# --- expiry / parsing ---

def test_select_expired_keeps_recent_drops_old():
    now = 1_000_000.0
    objects = [
        ("foo/old.m4a", now - 4 * 3600),
        ("foo/edge.m4a", now - 3 * 3600 - 1),
        ("foo/young.m4a", now - 60),
        ("foo/border.m4a", now - 3 * 3600 + 1),
    ]
    expired = select_expired(objects, ttl_seconds=3 * 3600, now=now)
    assert "foo/old.m4a" in expired
    assert "foo/edge.m4a" in expired
    assert "foo/young.m4a" not in expired
    assert "foo/border.m4a" not in expired


def test_parse_iso8601_handles_z_suffix():
    assert _parse_iso8601("2026-05-10T03:24:15.000Z") == datetime(
        2026, 5, 10, 3, 24, 15, tzinfo=timezone.utc
    ).timestamp()


def test_parse_list_response_extracts_keys_and_mtimes():
    body = """{
        "Name": "my-bucket",
        "KeyCount": 2,
        "Contents": [
            {"Key": "bytedance-asr-cli-20260510032415-uuid.m4a",
             "LastModified": "2026-05-10T03:24:15.000Z", "Size": 123},
            {"Key": "bytedance-asr-cli-20260510040000-uuid.mp3",
             "LastModified": "2026-05-10T04:00:00.000Z", "Size": 456}
        ]
    }"""
    rows = _parse_list_response(body)
    keys = [k for k, _ in rows]
    assert keys[0].endswith(".m4a")
    assert keys[1].endswith(".mp3")
    assert rows[1][1] > rows[0][1]


def test_parse_list_response_empty_bucket():
    """TOS returns no `Contents` field when KeyCount == 0."""
    body = '{"Name": "b", "KeyCount": 0, "MaxKeys": 1000, "IsTruncated": false}'
    assert _parse_list_response(body) == []


# --- safety: naming + list_prefix ---

VALID_KEYS = [
    "bytedance-asr-cli-20260510120000-3c6f1d8a-4b7e-4c91-8d23-a1b2c3d4e5f6.m4a",
    "tmp/bytedance-asr-cli-20260510120000-3c6f1d8a-4b7e-4c91-8d23-a1b2c3d4e5f6.mp3",
    "deep/nested/bytedance-asr-cli-19990101000000-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee.flac",
]

INVALID_KEYS = [
    "bytedance-asr-cli-uuid.m4a",                                 # no timestamp
    "bytedance-asr-cli-20260510120000-not-a-uuid.m4a",            # bad uuid
    "important/customer-data.m4a",                                # totally unrelated
    "bytedance-asr-cli-20260510120000-3c6f1d8a-4b7e-4c91-8d23-a1b2c3d4e5f6",  # no ext
    "bytedance-asr-cli-2026051012000-3c6f1d8a-4b7e-4c91-8d23-a1b2c3d4e5f6.m4a",  # 13-digit ts
    "bytedance-asr-cli-20260510120000-3c6f1d8a-4b7e-4c91-8d23-a1b2c3d4e5f6.M4A",  # uppercase ext
    "Bytedance-asr-cli-20260510120000-uuid.m4a",                  # capitalised prefix
    "bytedance-asr-cli-20260510120000-3c6f1d8a-4b7e-4c91-8d23-a1b2c3d4e5f6.m4a.bak",  # double ext
]


def test_is_our_object_accepts_valid_names():
    for key in VALID_KEYS:
        assert is_our_object(key), key


def test_is_our_object_rejects_other_files():
    for key in INVALID_KEYS:
        assert not is_our_object(key), key


def _cfg(prefix=""):
    return config.Config(
        api_key="k", access_key_id="a", secret_access_key="s",
        tos_bucket="b", tos_region="cn-hongkong", tos_key_prefix=prefix,
    )


def test_list_prefix_empty_user_prefix():
    assert list_prefix(_cfg("")) == NAME_PREFIX


def test_list_prefix_with_user_prefix():
    assert list_prefix(_cfg("tmp")) == f"tmp/{NAME_PREFIX}"
    assert list_prefix(_cfg("tmp/")) == f"tmp/{NAME_PREFIX}"
    assert list_prefix(_cfg("a/b")) == f"a/b/{NAME_PREFIX}"
    assert list_prefix(_cfg("/a/b/")) == f"a/b/{NAME_PREFIX}"
