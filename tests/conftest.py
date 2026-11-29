from __future__ import annotations

from pathlib import Path

import pytest

from persona_zero.config import Settings, settings_from_env
from persona_zero.memory import Store

FAKE_TOKEN = "123456789:AAFakeTokenForTestsOnly_0123456789abc"
FAKE_XAI_KEY = "xai-FAKEKEYFORTESTSONLY1234567890"
REPO = Path(__file__).resolve().parent.parent


def make_env(tmp_path: Path, **extra: str) -> dict[str, str]:
    env = {
        "BOT_TOKEN": FAKE_TOKEN,
        "XAI_API_KEY": FAKE_XAI_KEY,
        "DATABASE_PATH": str(tmp_path / "data" / "pz.db"),
        "PERSONAS_DIR": str(REPO / "personas"),
        "SAFETY_ID_SALT": "test-salt-value-123456",
    }
    env.update(extra)
    return env


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    return make_env(tmp_path)


@pytest.fixture
def settings(env: dict[str, str]) -> Settings:
    return settings_from_env(env)


@pytest.fixture
def store(tmp_path: Path) -> Store:
    s = Store(tmp_path / "t.db")
    s.migrate()
    yield s  # type: ignore[misc]
    s.close()
