from __future__ import annotations

import os
from pathlib import Path

import pytest

from persona_zero.config import ConfigError, load_env_file, settings_from_env
from tests.conftest import FAKE_TOKEN, FAKE_XAI_KEY, make_env


def test_valid_env(env: dict[str, str]) -> None:
    s = settings_from_env(env)
    assert s.xai_model == "grok-4.3"
    assert s.xai_reasoning_effort == "none"
    assert s.max_input_chars == 2000
    assert s.allow_parody is False


def test_missing_secrets(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="BOT_TOKEN is not set"):
        settings_from_env({})
    with pytest.raises(ConfigError, match="XAI_API_KEY is not set"):
        settings_from_env({"BOT_TOKEN": FAKE_TOKEN})
    assert settings_from_env({}, need_secrets=False).bot_token == ""


def test_bad_token_shape_does_not_echo_value() -> None:
    with pytest.raises(ConfigError) as err:
        settings_from_env({"BOT_TOKEN": "not-a-token", "XAI_API_KEY": "k"})
    assert "not-a-token" not in str(err.value)


def test_repr_hides_secrets(env: dict[str, str]) -> None:
    text = repr(settings_from_env(env))
    assert FAKE_TOKEN not in text
    assert FAKE_XAI_KEY not in text
    assert "test-salt-value" not in text


def test_safety_identifier_is_opaque_and_stable(env: dict[str, str]) -> None:
    s = settings_from_env(env)
    a = s.safety_identifier(424242)
    assert a == s.safety_identifier(424242)
    assert a != s.safety_identifier(424243)
    assert "424242" not in a
    other = settings_from_env({**env, "SAFETY_ID_SALT": "different-salt-value"})
    assert other.safety_identifier(424242) != a


@pytest.mark.parametrize("url", ["http://api.example.com/v1", "ftp://x", "https://"])
def test_rejects_insecure_base_url(env: dict[str, str], url: str) -> None:
    with pytest.raises(ConfigError):
        settings_from_env({**env, "XAI_BASE_URL": url})


def test_allows_http_localhost_for_mocks(env: dict[str, str]) -> None:
    assert settings_from_env({**env, "XAI_BASE_URL": "http://127.0.0.1:9/v1"}).xai_base_url


def test_range_checks(env: dict[str, str]) -> None:
    with pytest.raises(ConfigError, match="MAX_INPUT_CHARS"):
        settings_from_env({**env, "MAX_INPUT_CHARS": "999999"})
    with pytest.raises(ConfigError, match="integer"):
        settings_from_env({**env, "FREE_DAILY_MESSAGES": "many"})
    with pytest.raises(ConfigError, match="XAI_REASONING_EFFORT"):
        settings_from_env({**env, "XAI_REASONING_EFFORT": "max"})


def test_webhook_requires_secret_and_https(env: dict[str, str]) -> None:
    with pytest.raises(ConfigError, match="WEBHOOK_SECRET"):
        settings_from_env({**env, "WEBHOOK_URL": "https://bot.example.com"})
    with pytest.raises(ConfigError, match="https"):
        settings_from_env(
            {**env, "WEBHOOK_URL": "http://bot.example.com", "WEBHOOK_SECRET": "x" * 20}
        )
    ok = settings_from_env(
        {**env, "WEBHOOK_URL": "https://bot.example.com", "WEBHOOK_SECRET": "x" * 20}
    )
    assert ok.webhook_url == "https://bot.example.com"


def test_env_file_must_be_private(tmp_path: Path) -> None:
    path = tmp_path / "env"
    path.write_text("BOT_TOKEN=abc\n# c\nX='y'\n")
    path.chmod(0o644)
    with pytest.raises(ConfigError, match="chmod 600"):
        load_env_file(path)
    path.chmod(0o600)
    assert load_env_file(path) == {"BOT_TOKEN": "abc", "X": "y"}


def test_reads_os_environ_by_default(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for k, v in make_env(tmp_path).items():
        monkeypatch.setenv(k, v)
    assert settings_from_env().xai_api_key == FAKE_XAI_KEY
    assert os.environ["BOT_TOKEN"] == FAKE_TOKEN
