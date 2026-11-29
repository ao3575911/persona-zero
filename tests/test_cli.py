from __future__ import annotations

import json
import stat
from pathlib import Path

import pytest

from persona_zero import __version__
from persona_zero.cli import main
from persona_zero.memory import Store
from tests.conftest import FAKE_TOKEN, FAKE_XAI_KEY, REPO


@pytest.fixture(autouse=True)
def cli_env(monkeypatch: pytest.MonkeyPatch, env: dict[str, str]) -> None:
    for k, v in env.items():
        monkeypatch.setenv(k, v)


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as err:
        main(["--version"])
    assert err.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_persona_lint_and_list(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["persona", "lint"]) == 0
    assert "10 of 10 card(s) valid" in capsys.readouterr().out
    assert main(["persona", "list"]) == 0
    out = capsys.readouterr().out
    assert out.count("original") == 7 and "campaigner" not in out
    assert main(["persona", "list", "--all"]) == 0
    assert "campaigner" in capsys.readouterr().out


def test_persona_lint_single_file_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text("id: Bad\nkind: original\n")
    assert main(["persona", "lint", str(bad)]) == 1
    assert "FAIL" in capsys.readouterr().out
    assert main(["persona", "lint", str(REPO / "personas" / "dealmaker.yaml")]) == 0


def test_persona_add(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PERSONAS_DIR", str(tmp_path))
    assert main(["persona", "add", "my-voice", "--name", "My Voice"]) == 0
    assert (tmp_path / "my-voice.yaml").exists()
    assert main(["persona", "add", "my-voice", "--name", "My Voice"]) == 1
    assert "already exists" in capsys.readouterr().out
    assert main(["persona", "add", "imp", "--name", "Imp", "--parody-of", "Jane Roe"]) == 0
    assert main(["persona", "lint"]) == 0


def test_migrate_and_status(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["migrate", "--status"]) == 0
    assert "schema version 0" in capsys.readouterr().out
    assert main(["migrate"]) == 0
    assert "applied [1]" in capsys.readouterr().out
    assert main(["migrate"]) == 0
    assert "already up to date" in capsys.readouterr().out


def test_export_writes_private_file(
    tmp_path: Path, env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    store = Store(env["DATABASE_PATH"])
    store.migrate()
    store.add_turn(5, "p", "q", "a")
    store.close()
    out = tmp_path / "dump.json"
    assert main(["export", "--user", "5", "--out", str(out)]) == 0
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    data = json.loads(out.read_text())
    assert len(data["messages"]) == 2
    assert FAKE_TOKEN not in out.read_text() and FAKE_XAI_KEY not in out.read_text()
    assert "2 message(s)" in capsys.readouterr().out


def test_doctor_passes_after_migrate_and_never_prints_secrets(
    capsys: pytest.CaptureFixture[str],
) -> None:
    main(["migrate"])
    capsys.readouterr()
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "ok    config" in out and "ok    database" in out and "ok    personas" in out
    assert FAKE_TOKEN not in out and FAKE_XAI_KEY not in out


def test_doctor_fails_when_database_not_migrated(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["doctor"]) == 1
    assert "FAIL  database" in capsys.readouterr().out


def test_doctor_reports_bad_config(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("BOT_TOKEN")
    assert main(["doctor"]) == 1
    assert "BOT_TOKEN is not set" in capsys.readouterr().out


def test_run_without_secrets_exits_with_config_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("XAI_API_KEY")
    assert main(["run"]) == 2
    assert "XAI_API_KEY is not set" in capsys.readouterr().err


def test_run_refuses_when_no_personas(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PERSONAS_DIR", str(tmp_path))
    assert main(["run"]) == 1
    assert "no enabled personas" in capsys.readouterr().out


def test_env_file_option_rejects_open_permissions(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    f = tmp_path / ".env"
    f.write_text("BOT_TOKEN=x\n")
    f.chmod(0o644)
    assert main(["--env-file", str(f), "migrate", "--status"]) == 2
    assert "chmod 600" in capsys.readouterr().err
