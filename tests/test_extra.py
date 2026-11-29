from __future__ import annotations

import runpy
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from persona_zero import cli
from persona_zero.config import settings_from_env
from persona_zero.doctor import run_checks
from persona_zero.ratelimit import SlidingWindowLimiter
from tests.conftest import FAKE_TOKEN


def test_rate_limiter_window_and_retry_after() -> None:
    now = [0.0]
    lim = SlidingWindowLimiter(2, 10.0, clock=lambda: now[0])
    assert lim.check(1) == (True, 0.0)
    assert lim.check(1)[0] is True
    allowed, wait = lim.check(1)
    assert allowed is False and wait == 10.0
    assert lim.check(2)[0] is True  # keys are independent
    now[0] = 4.0
    assert lim.check(1) == (False, 6.0)
    now[0] = 10.0
    assert lim.check(1)[0] is True


def test_rate_limiter_prune_drops_idle_keys() -> None:
    now = [0.0]
    lim = SlidingWindowLimiter(1, 5.0, clock=lambda: now[0])
    lim.check(1)
    now[0] = 6.0
    lim.prune()
    assert lim.check(1)[0] is True


def test_owner_id_parsing(env: dict[str, str]) -> None:
    assert settings_from_env({**env, "OWNER_ID": "12345"}).owner_id == 12345
    assert settings_from_env({**env, "OWNER_ID": "abc"}).owner_id is None
    assert settings_from_env({**env, "ALLOW_PARODY": "true"}).allow_parody is True
    assert settings_from_env({**env, "XAI_TIMEOUT_SECONDS": "12.5"}).xai_timeout_seconds == 12.5


def test_float_validation(env: dict[str, str]) -> None:
    from persona_zero.config import ConfigError

    with pytest.raises(ConfigError):
        settings_from_env({**env, "XAI_TIMEOUT_SECONDS": "soon"})
    with pytest.raises(ConfigError):
        settings_from_env({**env, "XAI_TIMEOUT_SECONDS": "9999"})


@respx.mock
def test_doctor_online_reports_reachability(env: dict[str, str], tmp_path: Path) -> None:
    respx.get("https://api.x.ai/v1/models").mock(return_value=httpx.Response(200, json={}))
    respx.get(f"https://api.telegram.org/bot{FAKE_TOKEN}/getMe").mock(
        return_value=httpx.Response(200, json={"ok": True})
    )
    checks = {c.name: c for c in run_checks(env, online=True)}
    assert checks["xai_reachable"].ok and checks["telegram_reachable"].ok
    assert FAKE_TOKEN not in "".join(c.detail for c in checks.values())


@respx.mock
def test_doctor_online_failures_do_not_leak(env: dict[str, str]) -> None:
    respx.get("https://api.x.ai/v1/models").mock(side_effect=httpx.ConnectError("no route"))
    respx.get(f"https://api.telegram.org/bot{FAKE_TOKEN}/getMe").mock(
        return_value=httpx.Response(401)
    )
    checks = {c.name: c for c in run_checks(env, online=True)}
    assert not checks["xai_reachable"].ok and not checks["telegram_reachable"].ok
    assert checks["xai_reachable"].detail == "ConnectError"


def test_doctor_flags_missing_personas_dir(env: dict[str, str], tmp_path: Path) -> None:
    checks = {c.name: c for c in run_checks({**env, "PERSONAS_DIR": str(tmp_path / "nope")})}
    assert not checks["personas"].ok


def test_run_command_wires_everything(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    seen: dict[str, Any] = {}

    def fake_run(settings: Any, store: Any, library: Any, llm: Any) -> None:
        seen["personas"] = len(library)
        seen["schema"] = store.schema_version()
        store.close()

    monkeypatch.setattr("persona_zero.bot.run", fake_run)
    assert cli.main(["run"]) == 0
    assert seen == {"personas": 7, "schema": 1}


def test_module_entrypoint(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["pz", "--version"])
    with pytest.raises(SystemExit) as err:
        runpy.run_module("persona_zero", run_name="__main__")
    assert err.value.code == 0
    assert "pz 0.1.0" in capsys.readouterr().out


def test_fatal_startup_error_never_prints_the_token(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    from telegram.error import InvalidToken

    for k, v in env.items():
        monkeypatch.setenv(k, v)

    def boom(*_: Any) -> None:
        raise InvalidToken(f"The token `{FAKE_TOKEN}` was rejected by the server.")

    monkeypatch.setattr("persona_zero.bot.run", boom)
    assert cli.main(["run"]) == 1
    captured = capsys.readouterr()
    assert FAKE_TOKEN not in captured.err + captured.out
    assert "InvalidToken" in captured.err


def test_unexpected_cli_error_is_redacted(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    for k, v in env.items():
        monkeypatch.setenv(k, v)

    def boom(_: Any) -> int:
        raise RuntimeError(f"oops {FAKE_TOKEN}")

    monkeypatch.setattr(cli, "_cmd_migrate", boom)
    assert cli.main(["migrate"]) == 1
    assert FAKE_TOKEN not in capsys.readouterr().err
