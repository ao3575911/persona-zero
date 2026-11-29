"""`pz` command line: run, persona, doctor, migrate, export."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from persona_zero import __version__
from persona_zero.config import ConfigError, Settings, load_env_file, settings_from_env
from persona_zero.logging_setup import redact, setup_logging
from persona_zero.memory import Store
from persona_zero.personas import (
    PersonaError,
    PersonaLibrary,
    lint_card,
    lint_directory,
    load_card,
    scaffold_card,
)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="pz", description="Persona Zero command line.")
    p.add_argument("--version", action="version", version=f"pz {__version__}")
    p.add_argument("--env-file", type=Path, help="KEY=VALUE file (must be chmod 600)")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("run", help="start the bot (polling, or webhook if WEBHOOK_URL is set)")

    persona = sub.add_parser("persona", help="manage persona cards")
    psub = persona.add_subparsers(dest="pcmd", required=True)
    plist = psub.add_parser("list", help="list persona cards")
    plist.add_argument("--all", action="store_true", help="include disabled cards")
    plint = psub.add_parser("lint", help="validate persona cards")
    plint.add_argument("paths", nargs="*", type=Path)
    padd = psub.add_parser("add", help="scaffold a new, disabled persona card")
    padd.add_argument("id")
    padd.add_argument("--name", required=True)
    padd.add_argument("--parody-of", help="real person's name; creates a labelled parody card")

    doctor = sub.add_parser("doctor", help="check configuration, database and personas")
    doctor.add_argument("--online", action="store_true", help="also reach xAI and Telegram")

    migrate = sub.add_parser("migrate", help="apply database migrations")
    migrate.add_argument("--status", action="store_true", help="show the schema version only")

    export = sub.add_parser("export", help="export stored data as JSON (contains chat text)")
    scope = export.add_mutually_exclusive_group(required=True)
    scope.add_argument("--user", type=int)
    scope.add_argument("--all", action="store_true")
    export.add_argument("--out", type=Path, required=True)
    return p


def _settings(args: argparse.Namespace, *, need_secrets: bool) -> Settings:
    env = dict(os.environ)
    if args.env_file:
        env.update(load_env_file(args.env_file))
    return settings_from_env(env, need_secrets=need_secrets)


def _cmd_run(args: argparse.Namespace) -> int:
    from persona_zero.bot import run
    from persona_zero.llm import GrokClient

    settings = _settings(args, need_secrets=True)
    setup_logging(settings.log_level, settings.secrets())
    store = Store(settings.database_path)
    try:
        if store.schema_version() == 0:
            store.migrate()
        library = PersonaLibrary.load(settings.personas_dir, allow_parody=settings.allow_parody)
        if len(library) == 0:
            print("no enabled personas found; run `pz persona lint` and `pz persona list --all`")
            store.close()
            return 1
    except BaseException:
        store.close()
        raise
    logging.getLogger("persona_zero").info(
        "starting", extra={"version": __version__, "personas": len(library)}
    )
    try:
        run(settings, store, library, GrokClient(settings))  # closes store on shutdown
    except Exception as exc:
        # Library exceptions can embed the bot token in their text; log and print it redacted.
        logging.getLogger("persona_zero").error(
            "fatal", extra={"error_class": type(exc).__name__}, exc_info=True
        )
        print(
            f"fatal: {type(exc).__name__}: {redact(str(exc), settings.secrets())}", file=sys.stderr
        )
        return 1
    return 0


def _cmd_persona(args: argparse.Namespace) -> int:
    settings = _settings(args, need_secrets=False)
    directory = settings.personas_dir
    if args.pcmd == "list":
        for path in sorted(directory.glob("*.yaml")):
            try:
                card = load_card(path, directory)
            except PersonaError as exc:
                print(f"INVALID  {path.name}: {exc}")
                continue
            if card.enabled or args.all:
                state = "on " if card.enabled else "off"
                print(f"{state}  {card.id:<24} {card.kind:<18} {card.display_name}")
        return 0
    if args.pcmd == "lint":
        if args.paths:
            bad = 0
            for path in args.paths:
                import yaml

                data = yaml.safe_load(path.read_text(encoding="utf-8"))
                problems = lint_card(data, path.parent)
                bad += bool(problems)
                print(f"{'FAIL' if problems else 'ok  '}  {path}: {'; '.join(problems)}")
            return 1 if bad else 0
        report = lint_directory(directory)
        for name, problems in report.items():
            print(f"FAIL  {name}: {'; '.join(problems)}")
        total = len(list(directory.glob("*.yaml")))
        print(f"{total - len(report)} of {total} card(s) valid")
        return 1 if report else 0
    try:
        path = scaffold_card(directory, args.id, args.name, args.parody_of)
    except PersonaError as exc:
        print(f"error: {exc}")
        return 1
    print(f"created {path} (disabled).")
    print("Edit the prompt, run `pz persona lint`, then set enabled: true.")
    return 0


def _cmd_doctor(args: argparse.Namespace) -> int:
    from persona_zero.doctor import run_checks

    env = dict(os.environ)
    if args.env_file:
        env.update(load_env_file(args.env_file))
    checks = run_checks(env, online=args.online)
    for c in checks:
        print(f"{'ok  ' if c.ok else 'FAIL'}  {c.name}: {c.detail}")
    return 0 if all(c.ok for c in checks) else 1


def _cmd_migrate(args: argparse.Namespace) -> int:
    settings = _settings(args, need_secrets=False)
    store = Store(settings.database_path)
    try:
        if args.status:
            print(f"schema version {store.schema_version()}")
            return 0
        applied = store.migrate()
        print(f"applied {applied}" if applied else "already up to date")
        print(f"schema version {store.schema_version()}")
        return 0
    finally:
        store.close()


def _cmd_export(args: argparse.Namespace) -> int:
    settings = _settings(args, need_secrets=False)
    store = Store(settings.database_path)
    try:
        data = store.export(None if args.all else args.user)
    finally:
        store.close()
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
    print(f"wrote {args.out} (mode 600): {len(data['messages'])} message(s)")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    handlers = {
        "run": _cmd_run,
        "persona": _cmd_persona,
        "doctor": _cmd_doctor,
        "migrate": _cmd_migrate,
        "export": _cmd_export,
    }
    try:
        return handlers[args.cmd](args)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"error: {type(exc).__name__}: {redact(str(exc))}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
