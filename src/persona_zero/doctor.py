"""Operator health checks for `pz doctor`. Output never contains a secret."""

from __future__ import annotations

import asyncio
import os
import stat
from dataclasses import dataclass
from pathlib import Path

import httpx

from persona_zero.config import ConfigError, Settings, settings_from_env
from persona_zero.llm import GrokClient
from persona_zero.memory import SCHEMA_VERSION, Store
from persona_zero.personas import lint_directory


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str = ""


def run_checks(env: dict[str, str] | None = None, *, online: bool = False) -> list[Check]:
    results: list[Check] = []
    try:
        settings = settings_from_env(env)
    except ConfigError as exc:
        return [Check("config", False, str(exc))]
    results.append(Check("config", True, "environment valid"))
    results.extend(_local_checks(settings))
    if online:
        results.extend(asyncio.run(_online_checks(settings)))
    return results


def _local_checks(settings: Settings) -> list[Check]:
    out: list[Check] = []
    db_dir = settings.database_path.parent
    if db_dir.exists():
        mode = stat.S_IMODE(db_dir.stat().st_mode)
        out.append(Check("data_dir_mode", not mode & 0o007, f"{db_dir} mode {oct(mode)}"))
    try:
        store = Store(settings.database_path)
        version = store.schema_version()
        store.close()
        out.append(
            Check(
                "database",
                version == SCHEMA_VERSION,
                f"schema {version}, expected {SCHEMA_VERSION}",
            )
        )
    except Exception as exc:
        out.append(Check("database", False, type(exc).__name__))
    if settings.personas_dir.is_dir():
        problems = lint_directory(settings.personas_dir)
        out.append(Check("personas", not problems, f"{len(problems)} card(s) with problems"))
    else:
        out.append(Check("personas", False, f"{settings.personas_dir} not found"))
    usage = os.statvfs(db_dir if db_dir.exists() else Path("."))
    free_mb = usage.f_bavail * usage.f_frsize // (1024 * 1024)
    out.append(Check("disk", free_mb >= 100, f"{free_mb} MB free"))
    return out


async def _online_checks(settings: Settings) -> list[Check]:
    out: list[Check] = []
    client = GrokClient(settings)
    try:
        out.append(Check("xai_reachable", await client.ping(), "GET /models"))
    except httpx.HTTPError as exc:
        out.append(Check("xai_reachable", False, type(exc).__name__))
    finally:
        await client.aclose()
    try:
        async with httpx.AsyncClient(timeout=10) as http:
            resp = await http.get(f"https://api.telegram.org/bot{settings.bot_token}/getMe")
        out.append(
            Check("telegram_reachable", resp.status_code == 200, f"status {resp.status_code}")
        )
    except httpx.HTTPError as exc:
        out.append(Check("telegram_reachable", False, type(exc).__name__))
    return out
