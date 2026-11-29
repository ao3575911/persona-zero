"""SQLite store: users, per-persona history, usage, idempotency. WAL plus a write lock."""

from __future__ import annotations

import contextlib
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from persona_zero.errors import DbBusy

SCHEMA_VERSION = 1

_MIGRATIONS: dict[int, str] = {
    1: """
    CREATE TABLE users (
        user_id INTEGER PRIMARY KEY,
        persona_id TEXT,
        accepted_terms_at TEXT,
        created_at TEXT NOT NULL
    );
    CREATE TABLE messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        persona_id TEXT NOT NULL,
        role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
        content TEXT NOT NULL,
        tokens INTEGER NOT NULL,
        created_at TEXT NOT NULL
    );
    CREATE INDEX idx_messages_thread ON messages (user_id, persona_id, id);
    CREATE TABLE processed_updates (
        update_id INTEGER PRIMARY KEY,
        seen_at REAL NOT NULL
    );
    CREATE TABLE usage (
        user_id INTEGER NOT NULL,
        day TEXT NOT NULL,
        messages INTEGER NOT NULL DEFAULT 0,
        prompt_tokens INTEGER NOT NULL DEFAULT 0,
        completion_tokens INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (user_id, day)
    );
    """,
}


def estimate_tokens(text: str) -> int:
    """Cheap upper-ish estimate: one token per four characters, minimum one."""
    return max(1, (len(text) + 3) // 4)


def today_utc() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


class Store:
    def __init__(self, path: Path | str, *, busy_timeout_ms: int = 5000) -> None:
        self._path = str(path)
        if self._path != ":memory:":
            Path(self._path).parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            self._path,
            check_same_thread=False,
            timeout=busy_timeout_ms / 1000,
            isolation_level=None,
        )
        self._conn.row_factory = sqlite3.Row
        self._conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)}")
        self._conn.execute("PRAGMA journal_mode = WAL")
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA synchronous = NORMAL")
        if self._path != ":memory:":
            Path(self._path).chmod(0o600)

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                yield self._conn
                self._conn.execute("COMMIT")
            except sqlite3.OperationalError as exc:
                self._rollback()
                if "locked" in str(exc) or "busy" in str(exc):
                    raise DbBusy(str(exc)) from exc
                raise
            except BaseException:
                self._rollback()
                raise

    def _rollback(self) -> None:
        with contextlib.suppress(sqlite3.OperationalError):
            self._conn.execute("ROLLBACK")

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # schema ---------------------------------------------------------------
    def schema_version(self) -> int:
        with self._lock:
            row = self._conn.execute("PRAGMA user_version").fetchone()
            return int(row[0])

    def migrate(self) -> list[int]:
        """Apply pending migrations in order. Returns the versions applied."""
        applied: list[int] = []
        with self._lock:
            current = self.schema_version()
            for version in sorted(_MIGRATIONS):
                if version <= current:
                    continue
                with self._tx() as conn:
                    for stmt in _MIGRATIONS[version].split(";"):
                        if stmt.strip():
                            conn.execute(stmt)
                    conn.execute(f"PRAGMA user_version = {int(version)}")
                applied.append(version)
        return applied

    def ping(self) -> bool:
        with self._lock:
            return bool(self._conn.execute("SELECT 1").fetchone()[0] == 1)

    # users ----------------------------------------------------------------
    def _ensure_user(self, conn: sqlite3.Connection, user_id: int) -> None:
        conn.execute(
            "INSERT OR IGNORE INTO users (user_id, created_at) VALUES (?, ?)",
            (user_id, datetime.now(UTC).isoformat()),
        )

    def get_persona(self, user_id: int) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT persona_id FROM users WHERE user_id = ?", (user_id,)
            ).fetchone()
        return row["persona_id"] if row else None

    def set_persona(self, user_id: int, persona_id: str) -> None:
        with self._tx() as conn:
            self._ensure_user(conn, user_id)
            conn.execute("UPDATE users SET persona_id = ? WHERE user_id = ?", (persona_id, user_id))

    def accepted_terms(self, user_id: int) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT accepted_terms_at FROM users WHERE user_id = ?", (user_id,)
            ).fetchone()
        return bool(row and row["accepted_terms_at"])

    def accept_terms(self, user_id: int) -> None:
        with self._tx() as conn:
            self._ensure_user(conn, user_id)
            conn.execute(
                "UPDATE users SET accepted_terms_at = ? WHERE user_id = ?",
                (datetime.now(UTC).isoformat(), user_id),
            )

    # history --------------------------------------------------------------
    def add_turn(self, user_id: int, persona_id: str, user_text: str, reply: str) -> None:
        now = datetime.now(UTC).isoformat()
        with self._tx() as conn:
            for role, text in (("user", user_text), ("assistant", reply)):
                conn.execute(
                    "INSERT INTO messages (user_id, persona_id, role, content, tokens, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (user_id, persona_id, role, text, estimate_tokens(text), now),
                )

    def history(self, user_id: int, persona_id: str, token_budget: int) -> list[dict[str, str]]:
        """Most recent messages that fit `token_budget`, oldest first, starting on a user turn."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT role, content, tokens FROM messages WHERE user_id = ? AND persona_id = ?"
                " ORDER BY id DESC LIMIT 200",
                (user_id, persona_id),
            ).fetchall()
        chosen: list[sqlite3.Row] = []
        used = 0
        for row in rows:
            if used + row["tokens"] > token_budget:
                break
            chosen.append(row)
            used += row["tokens"]
        chosen.reverse()
        while chosen and chosen[0]["role"] != "user":
            chosen.pop(0)
        return [{"role": r["role"], "content": r["content"]} for r in chosen]

    def clear_history(self, user_id: int, persona_id: str | None = None) -> int:
        with self._tx() as conn:
            if persona_id is None:
                cur = conn.execute("DELETE FROM messages WHERE user_id = ?", (user_id,))
            else:
                cur = conn.execute(
                    "DELETE FROM messages WHERE user_id = ? AND persona_id = ?",
                    (user_id, persona_id),
                )
            return cur.rowcount

    def forget_user(self, user_id: int) -> None:
        with self._tx() as conn:
            conn.execute("DELETE FROM messages WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM usage WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM users WHERE user_id = ?", (user_id,))

    # usage ----------------------------------------------------------------
    def usage_today(self, user_id: int) -> tuple[int, int]:
        """Returns (messages, total_tokens) used today (UTC)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT messages, prompt_tokens + completion_tokens AS t FROM usage"
                " WHERE user_id = ? AND day = ?",
                (user_id, today_utc()),
            ).fetchone()
        return (int(row["messages"]), int(row["t"])) if row else (0, 0)

    def add_usage(self, user_id: int, prompt_tokens: int, completion_tokens: int) -> None:
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO usage (user_id, day, messages, prompt_tokens, completion_tokens)"
                " VALUES (?, ?, 1, ?, ?)"
                " ON CONFLICT (user_id, day) DO UPDATE SET messages = messages + 1,"
                " prompt_tokens = prompt_tokens + excluded.prompt_tokens,"
                " completion_tokens = completion_tokens + excluded.completion_tokens",
                (user_id, today_utc(), prompt_tokens, completion_tokens),
            )

    # idempotency ----------------------------------------------------------
    def claim_update(self, update_id: int, *, retain_seconds: float = 172_800) -> bool:
        """True the first time an update_id is seen, False for a duplicate delivery."""
        now = time.time()
        with self._tx() as conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO processed_updates (update_id, seen_at) VALUES (?, ?)",
                (update_id, now),
            )
            claimed = cur.rowcount == 1
            if claimed:
                conn.execute(
                    "DELETE FROM processed_updates WHERE seen_at < ?", (now - retain_seconds,)
                )
            return claimed

    # export ---------------------------------------------------------------
    def export(self, user_id: int | None = None) -> dict[str, Any]:
        """Dump users, messages and usage as plain data. Contains conversation text."""
        where, args = ("", ()) if user_id is None else (" WHERE user_id = ?", (user_id,))
        with self._lock:

            def rows(table: str, order: str) -> list[dict[str, Any]]:
                cur = self._conn.execute(f"SELECT * FROM {table}{where} ORDER BY {order}", args)  # noqa: S608
                return [dict(r) for r in cur.fetchall()]

            return {
                "schema_version": self.schema_version(),
                "exported_at": datetime.now(UTC).isoformat(),
                "users": rows("users", "user_id"),
                "messages": rows("messages", "id"),
                "usage": rows("usage", "user_id, day"),
            }
