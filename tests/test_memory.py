from __future__ import annotations

import sqlite3
import stat
from pathlib import Path

import pytest

from persona_zero.errors import DbBusy
from persona_zero.memory import SCHEMA_VERSION, Store, estimate_tokens


def test_migrate_is_idempotent(tmp_path: Path) -> None:
    s = Store(tmp_path / "m.db")
    assert s.schema_version() == 0
    assert s.migrate() == [1]
    assert s.migrate() == []
    assert s.schema_version() == SCHEMA_VERSION
    s.close()


def test_db_file_and_dir_permissions(tmp_path: Path) -> None:
    s = Store(tmp_path / "d" / "m.db")
    s.close()
    assert stat.S_IMODE((tmp_path / "d" / "m.db").stat().st_mode) == 0o600
    assert stat.S_IMODE((tmp_path / "d").stat().st_mode) == 0o700


def test_terms_and_persona(store: Store) -> None:
    assert not store.accepted_terms(1)
    store.accept_terms(1)
    assert store.accepted_terms(1)
    assert store.get_persona(1) is None
    store.set_persona(1, "a")
    store.set_persona(1, "b")
    assert store.get_persona(1) == "b"


def test_history_respects_token_budget_and_starts_on_user(store: Store) -> None:
    for i in range(6):
        store.add_turn(1, "p", f"question {i} " + "x" * 40, f"answer {i} " + "y" * 40)
    full = store.history(1, "p", 100_000)
    assert len(full) == 12 and full[0]["role"] == "user" and full[-1]["role"] == "assistant"
    small = store.history(1, "p", 60)
    assert small and small[0]["role"] == "user"
    assert sum(estimate_tokens(m["content"]) for m in small) <= 60
    assert store.history(1, "p", 1) == []


def test_history_is_per_persona_and_per_user(store: Store) -> None:
    store.add_turn(1, "a", "hi a", "hello a")
    store.add_turn(1, "b", "hi b", "hello b")
    store.add_turn(2, "a", "hi other", "hello other")
    assert [m["content"] for m in store.history(1, "a", 1000)] == ["hi a", "hello a"]
    assert store.clear_history(1, "a") == 2
    assert store.history(1, "a", 1000) == []
    assert store.history(1, "b", 1000)
    assert store.clear_history(1) == 2


def test_forget_user_removes_everything(store: Store) -> None:
    store.accept_terms(7)
    store.add_turn(7, "p", "q", "a")
    store.add_usage(7, 10, 5)
    store.forget_user(7)
    dump = store.export(7)
    assert dump["users"] == [] and dump["messages"] == [] and dump["usage"] == []
    assert store.usage_today(7) == (0, 0)


def test_usage_accumulates(store: Store) -> None:
    store.add_usage(1, 100, 20)
    store.add_usage(1, 50, 10)
    assert store.usage_today(1) == (2, 180)
    assert store.usage_today(2) == (0, 0)


def test_claim_update_is_idempotent(store: Store) -> None:
    assert store.claim_update(10) is True
    assert store.claim_update(10) is False
    assert store.claim_update(11) is True


def test_claim_update_prunes_old_rows(store: Store) -> None:
    store.claim_update(1)
    assert store.claim_update(2, retain_seconds=-1) is True
    assert store.claim_update(1) is True


def test_export_scopes(store: Store) -> None:
    store.add_turn(1, "p", "q1", "a1")
    store.add_turn(2, "p", "q2", "a2")
    assert len(store.export(1)["messages"]) == 2
    assert len(store.export()["messages"]) == 4


def test_busy_database_raises_dbbusy(tmp_path: Path) -> None:
    path = tmp_path / "busy.db"
    s = Store(path, busy_timeout_ms=50)
    s.migrate()
    other = sqlite3.connect(path, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(DbBusy):
            s.set_persona(1, "p")
    finally:
        other.execute("ROLLBACK")
        other.close()
    s.set_persona(1, "p")
    assert s.get_persona(1) == "p"
    s.close()


def test_ping(store: Store) -> None:
    assert store.ping()
