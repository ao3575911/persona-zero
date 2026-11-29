"""Settings loaded only from the environment. Secrets never appear in repr or logs."""

from __future__ import annotations

import hashlib
import os
import re
import stat
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

_EFFORTS = {"none", "low", "medium", "high", "xhigh"}
_TOKEN_RE = re.compile(r"^\d{3,}:[A-Za-z0-9_-]{20,}$")


class ConfigError(ValueError):
    """Raised for missing or invalid settings. The message never contains a secret."""


@dataclass(frozen=True)
class Settings:
    bot_token: str = field(repr=False)
    xai_api_key: str = field(repr=False)
    safety_salt: str = field(repr=False)
    xai_base_url: str = "https://api.x.ai/v1"
    xai_model: str = "grok-4.3"
    xai_reasoning_effort: str = "none"
    xai_timeout_seconds: float = 30.0
    xai_max_retries: int = 3
    breaker_threshold: int = 5
    breaker_cooldown_seconds: float = 30.0
    global_concurrency: int = 8
    database_path: Path = Path("data/pz.db")
    personas_dir: Path = Path("personas")
    free_daily_messages: int = 8
    max_input_chars: int = 2000
    max_output_tokens: int = 400
    history_token_budget: int = 4000
    daily_token_budget_per_user: int = 50000
    rate_limit_per_minute: int = 6
    owner_id: int | None = None
    allow_parody: bool = False
    webhook_url: str | None = None
    webhook_secret: str | None = field(default=None, repr=False)
    webhook_listen: str = "127.0.0.1"
    webhook_port: int = 8443
    log_level: str = "INFO"

    def safety_identifier(self, user_id: int) -> str:
        """Opaque, stable, salted hash of a Telegram user id. Never the raw id."""
        digest = hashlib.sha256(f"{self.safety_salt}:{user_id}".encode()).hexdigest()
        return f"pz-{digest[:32]}"

    def secrets(self) -> list[str]:
        values = [self.bot_token, self.xai_api_key, self.safety_salt, self.webhook_secret or ""]
        return [v for v in values if v]


def _int(env: Mapping[str, str], key: str, default: int, lo: int, hi: int) -> int:
    raw = env.get(key)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{key} must be an integer") from exc
    if not lo <= value <= hi:
        raise ConfigError(f"{key} must be between {lo} and {hi}")
    return value


def _float(env: Mapping[str, str], key: str, default: float, lo: float, hi: float) -> float:
    raw = env.get(key)
    if raw is None or raw == "":
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigError(f"{key} must be a number") from exc
    if not lo <= value <= hi:
        raise ConfigError(f"{key} must be between {lo} and {hi}")
    return value


def _bool(env: Mapping[str, str], key: str, default: bool) -> bool:
    raw = env.get(key)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _check_url(url: str, key: str) -> None:
    parsed = urlparse(url)
    local = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    if parsed.scheme != "https" and not (parsed.scheme == "http" and local):
        raise ConfigError(f"{key} must use https")
    if not parsed.hostname:
        raise ConfigError(f"{key} must include a host")


def settings_from_env(
    env: Mapping[str, str] | None = None, *, need_secrets: bool = True
) -> Settings:
    """Build Settings from `env` (defaults to os.environ)."""
    e = os.environ if env is None else env
    bot_token = e.get("BOT_TOKEN", "")
    xai_key = e.get("XAI_API_KEY", "")
    if need_secrets:
        if not bot_token:
            raise ConfigError("BOT_TOKEN is not set")
        if not _TOKEN_RE.match(bot_token):
            raise ConfigError("BOT_TOKEN does not look like a Telegram bot token")
        if not xai_key:
            raise ConfigError("XAI_API_KEY is not set")
    salt = e.get("SAFETY_ID_SALT") or hashlib.sha256(f"salt:{bot_token}".encode()).hexdigest()

    effort = e.get("XAI_REASONING_EFFORT", "none")
    if effort not in _EFFORTS:
        raise ConfigError(f"XAI_REASONING_EFFORT must be one of {sorted(_EFFORTS)}")
    base_url = e.get("XAI_BASE_URL", "https://api.x.ai/v1").rstrip("/")
    _check_url(base_url, "XAI_BASE_URL")

    webhook_url = e.get("WEBHOOK_URL") or None
    webhook_secret = e.get("WEBHOOK_SECRET") or None
    if webhook_url:
        _check_url(webhook_url, "WEBHOOK_URL")
        if not webhook_secret or len(webhook_secret) < 16:
            raise ConfigError("WEBHOOK_SECRET (16+ characters) is required with WEBHOOK_URL")

    owner_raw = e.get("OWNER_ID", "")
    owner_id = int(owner_raw) if owner_raw.strip().lstrip("-").isdigit() else None

    return Settings(
        bot_token=bot_token,
        xai_api_key=xai_key,
        safety_salt=salt,
        xai_base_url=base_url,
        xai_model=e.get("XAI_MODEL", "grok-4.3"),
        xai_reasoning_effort=effort,
        xai_timeout_seconds=_float(e, "XAI_TIMEOUT_SECONDS", 30.0, 1.0, 120.0),
        xai_max_retries=_int(e, "XAI_MAX_RETRIES", 3, 0, 6),
        breaker_threshold=_int(e, "BREAKER_THRESHOLD", 5, 1, 50),
        breaker_cooldown_seconds=_float(e, "BREAKER_COOLDOWN_SECONDS", 30.0, 1.0, 600.0),
        global_concurrency=_int(e, "GLOBAL_CONCURRENCY", 8, 1, 64),
        database_path=Path(e.get("DATABASE_PATH", "data/pz.db")),
        personas_dir=Path(e.get("PERSONAS_DIR", "personas")),
        free_daily_messages=_int(e, "FREE_DAILY_MESSAGES", 8, 1, 10_000),
        max_input_chars=_int(e, "MAX_INPUT_CHARS", 2000, 50, 4000),
        max_output_tokens=_int(e, "MAX_OUTPUT_TOKENS", 400, 50, 2000),
        history_token_budget=_int(e, "HISTORY_TOKEN_BUDGET", 4000, 200, 50_000),
        daily_token_budget_per_user=_int(e, "DAILY_TOKEN_BUDGET_PER_USER", 50_000, 1000, 5_000_000),
        rate_limit_per_minute=_int(e, "RATE_LIMIT_PER_MINUTE", 6, 1, 120),
        owner_id=owner_id,
        allow_parody=_bool(e, "ALLOW_PARODY", False),
        webhook_url=webhook_url,
        webhook_secret=webhook_secret,
        webhook_listen=e.get("WEBHOOK_LISTEN", "127.0.0.1"),
        webhook_port=_int(e, "WEBHOOK_PORT", 8443, 1, 65535),
        log_level=e.get("LOG_LEVEL", "INFO").upper(),
    )


def load_env_file(path: Path) -> dict[str, str]:
    """Parse KEY=VALUE lines. Refuses a file readable by group or others."""
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        raise ConfigError(f"{path} must not be readable by group or others (chmod 600)")
    out: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        out[key.strip()] = value.strip().strip('"').strip("'")
    return out
