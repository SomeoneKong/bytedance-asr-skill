"""Config loading for bytedance-asr CLI.

Config lives at a fixed path: ~/.bytedance_asr_cli/config.toml
"""
from __future__ import annotations

import math
import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

CONFIG_DIR = Path.home() / ".bytedance_asr_cli"
CONFIG_PATH = CONFIG_DIR / "config.toml"

CONFIG_TEMPLATE = """\
# bytedance-asr CLI config
# Get the credentials from the Volcengine console. See the bytedance-asr skill
# (rules/install.md) for the full step-by-step setup walkthrough.

[credentials]
# Doubao ASR API Key (UUID), from https://console.volcengine.com/speech/new/
# (the NEW console — NOT /speech/app)
api_key = ""

# IAM access key pair (Access Key ID starts with "AKLT"), from
# https://console.volcengine.com/iam/usermanage
access_key_id = ""
secret_access_key = ""

[tos]
# TOS bucket for audio upload, from https://console.volcengine.com/tos
# Authorize via the bucket policy "Folder Read/Write" template — do NOT add
# TOSFullAccess at the IAM level.
bucket = ""

# Region MUST match where the bucket lives. For overseas servers use
# cn-hongkong or ap-southeast-1; cn-beijing from outside China is ~15KB/s.
region = "cn-hongkong"

# Optional sub-path inside the bucket. Default empty = bucket root.
# Whatever you set here, every uploaded audio is named
#   <key_prefix>bytedance-asr-cli-<YYYYMMDDHHMMSS>-<uuid>.<ext>
# The fixed "bytedance-asr-cli-" filename prefix isolates these uploads from
# other files in the bucket so GC can never touch unrelated objects, even when
# key_prefix is empty.
key_prefix = ""

[gc]
# Lazy GC: before each transcribe, delete CLI-uploaded audio older than 3h
# from this bucket. Only objects whose filename starts with
# "bytedance-asr-cli-" (under key_prefix) are touched — other files are never
# affected. Set to false to disable; you can still trigger it with
# `bytedance-asr gc`.
enabled = true

[pricing]
# Doubao Seed-ASR 2.0 standard pricing in CNY per audio-hour. Adjust if your
# contract gives a different rate. Used only for the cost line in the
# transcribe summary log — never sent anywhere.
cny_per_hour = 0.8
"""


class ConfigError(Exception):
    """Raised when the config file is missing or malformed."""


@dataclass(frozen=True)
class Config:
    api_key: str
    access_key_id: str
    secret_access_key: str
    tos_bucket: str
    tos_region: str
    tos_key_prefix: str = ""
    gc_enabled: bool = True
    cny_per_hour: float = 0.8


def _validate(cfg: Config) -> None:
    missing = [name for name, val in (
        ("credentials.api_key", cfg.api_key),
        ("credentials.access_key_id", cfg.access_key_id),
        ("credentials.secret_access_key", cfg.secret_access_key),
        ("tos.bucket", cfg.tos_bucket),
        ("tos.region", cfg.tos_region),
    ) if not val]
    if missing:
        raise ConfigError(
            f"Missing or empty in {CONFIG_PATH}: {', '.join(missing)}"
        )

    # TOS bucket: lowercase letters/digits/hyphens, length 3-63, no leading/trailing hyphen.
    if not re.match(r"^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$", cfg.tos_bucket):
        raise ConfigError(
            f"Invalid tos.bucket: {cfg.tos_bucket!r} "
            "(must be lowercase, 3-63 chars, no leading/trailing hyphen)"
        )
    if not re.match(r"^[a-z0-9-]+$", cfg.tos_region):
        raise ConfigError(f"Invalid tos.region: {cfg.tos_region!r}")
    if cfg.tos_key_prefix:
        if ".." in cfg.tos_key_prefix:
            raise ConfigError(
                f"Invalid tos.key_prefix (path traversal not allowed): {cfg.tos_key_prefix!r}"
            )
        if not re.match(r"^[A-Za-z0-9._\-/]+$", cfg.tos_key_prefix):
            raise ConfigError(f"Invalid tos.key_prefix: {cfg.tos_key_prefix!r}")
    if cfg.cny_per_hour < 0:
        raise ConfigError(f"Invalid pricing.cny_per_hour: {cfg.cny_per_hour!r}")


def load() -> Config:
    if not CONFIG_PATH.exists():
        raise ConfigError(
            f"Config not found: {CONFIG_PATH}\n"
            "Run `bytedance-asr init` to create a template, then fill in your "
            "credentials. See the bytedance-asr skill for the full walkthrough."
        )

    try:
        raw = CONFIG_PATH.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ConfigError(
            f"Failed to read {CONFIG_PATH} as UTF-8: {exc}; re-save the file as UTF-8 (no BOM)"
        ) from exc

    try:
        data = tomllib.loads(raw)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Failed to parse {CONFIG_PATH}: {exc}") from exc

    creds = _require_table(data, "credentials")
    tos = _require_table(data, "tos")
    gc = _require_table(data, "gc")
    pricing = _require_table(data, "pricing")

    gc_enabled_raw = gc.get("enabled", True)
    if not isinstance(gc_enabled_raw, bool):
        raise ConfigError(
            f"Invalid gc.enabled: {gc_enabled_raw!r} (must be true or false, not a string)"
        )

    rate_raw = pricing.get("cny_per_hour", 0.8)
    if not isinstance(rate_raw, (int, float)) or isinstance(rate_raw, bool):
        raise ConfigError(
            f"Invalid pricing.cny_per_hour: {rate_raw!r} (must be a number)"
        )
    if not math.isfinite(float(rate_raw)):
        raise ConfigError(
            f"Invalid pricing.cny_per_hour: {rate_raw!r} (must be finite, not nan/inf)"
        )

    cfg = Config(
        api_key=_require_str(creds, "credentials.api_key"),
        access_key_id=_require_str(creds, "credentials.access_key_id"),
        secret_access_key=_require_str(creds, "credentials.secret_access_key"),
        tos_bucket=_require_str(tos, "tos.bucket"),
        tos_region=_require_str(tos, "tos.region"),
        tos_key_prefix=_require_str(tos, "tos.key_prefix"),
        gc_enabled=gc_enabled_raw,
        cny_per_hour=float(rate_raw),
    )
    _validate(cfg)
    return cfg


def _require_table(data: dict, name: str) -> dict:
    """Section may be missing entirely (defaults to empty dict), but if present
    it MUST be a TOML table — not a string / list / scalar.
    """
    val = data.get(name)
    if val is None:
        return {}
    if not isinstance(val, dict):
        raise ConfigError(
            f"Invalid [{name}] section: expected a TOML table, got {type(val).__name__}"
        )
    return val


def _require_str(table: dict, dotted_name: str) -> str:
    """Extract a string field. Empty / missing -> "" (later validated). Non-string
    types raise ConfigError instead of silently coercing via str().

    `dotted_name` MUST be of the form "<section>.<field>" so error messages
    show the full path the user wrote in the TOML file.
    """
    assert "." in dotted_name, f"dotted_name must be 'section.field', got {dotted_name!r}"
    field = dotted_name.split(".", 1)[1]
    val = table.get(field)
    if val is None:
        return ""
    if not isinstance(val, str):
        raise ConfigError(
            f"Invalid {dotted_name}: expected a string, got {type(val).__name__} ({val!r})"
        )
    return val.strip()


def init_template(force: bool = False) -> Path:
    """Write a config template. Returns the path written."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if CONFIG_PATH.exists() and not force:
        return CONFIG_PATH
    CONFIG_PATH.write_text(CONFIG_TEMPLATE, encoding="utf-8")
    try:
        CONFIG_PATH.chmod(0o600)
    except OSError:
        pass
    return CONFIG_PATH


def load_or_die() -> Config:
    """CLI helper: load config or exit with a friendly message."""
    try:
        return load()
    except ConfigError as exc:
        # First line is the actual failure; subsequent lines (e.g. the
        # "run init" hint) are continuation, not separate failures.
        lines = str(exc).splitlines() or [""]
        print(f"[bytedance-asr] FAILED stage=config error={lines[0]}", file=sys.stderr)
        for line in lines[1:]:
            print(f"[bytedance-asr] {line}", file=sys.stderr)
        sys.exit(2)
