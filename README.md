# Persona Zero

<p align="center">
  <img src="docs/assets/logo.svg" alt="Persona Zero mark: a gold mask inside an open red zero" width="160" height="160">
</p>

[![CI](https://github.com/ao3575911/persona-zero/actions/workflows/ci.yml/badge.svg)](https://github.com/ao3575911/persona-zero/actions/workflows/ci.yml)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue.svg)](LICENSE)

A Telegram chat bot with a library of labelled personas, powered by the xAI Grok API. The API key stays on the server. Users pick a voice and chat; the CLI is `pz`.

Site: https://ao3575911.github.io/persona-zero/

## Status

Version 0.1.0, unreleased until the maintainer signs the tag. The code is complete for the scope below and covered by tests that mock xAI. It has not been run against live Telegram or live xAI. Not in this version: Telegram Stars payments, an HTTP health endpoint (use `pz doctor`), user-made personas, group chats, voice.

## What it does

- Private chat only. Age and terms gate on first use.
- Seven original personas ship enabled. Three parody / AI impression cards ship disabled and need a code-reviewed change to enable.
- Per-user, per-persona memory in SQLite, trimmed to a token budget.
- Per-user rate limit, daily message cap and daily token cap.
- `/persona`, `/who`, `/reset`, `/forget`, `/terms`, `/support`, `/help`.

## Quickstart

Requires Python 3.12 or newer.

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt && pip install --no-deps -e .
cp .env.example ~/persona-zero.env && chmod 600 ~/persona-zero.env   # fill in BOT_TOKEN and XAI_API_KEY
pz --env-file ~/persona-zero.env migrate
pz --env-file ~/persona-zero.env doctor
pz --env-file ~/persona-zero.env run
```

Create the bot with @BotFather and an API key in the xAI console. Do not put either in a file inside this repository.

## The `pz` command

| Command | Purpose |
| --- | --- |
| `pz run` | Start the bot. Long polling by default; webhook when `WEBHOOK_URL` is set. |
| `pz persona list [--all]` | List cards, optionally including disabled ones. |
| `pz persona lint [PATH...]` | Validate cards. Exits non-zero on any problem. |
| `pz persona add ID --name NAME [--parody-of PERSON]` | Scaffold a disabled card and prompt file. |
| `pz doctor [--online]` | Check config, database, personas and disk. `--online` also reaches xAI and Telegram. |
| `pz migrate [--status]` | Apply database migrations. |
| `pz export (--user ID \| --all) --out FILE` | Export stored data as JSON, mode 600. Contains chat text. |

## Persona cards

Cards live in `personas/` as YAML with a prompt file in `personas/prompts/`. Rules enforced by `pz persona lint`:

- `kind` is `original` or `parody_impression`.
- A parody card needs `parody_of`, a `parody_label` containing "parody" and "not affiliated", and must ship with `enabled: false`.
- An original card must not set parody fields.
- Prompt files must stay inside the personas directory and under 4000 characters.

## Security model

- Secrets come only from the environment or a mode-600 env file. They are never logged: output is redacted by value and by pattern, and the `httpx` and `telegram` loggers that print request URLs are muted.
- User ids sent to xAI as `safety_identifier` are salted hashes.
- Input is length capped. Sexual content involving minors, deepfake and undressing requests, fabricated political quotes and sexual content on real-person personas are blocked before any model call. Replies are screened again.
- xAI calls retry only on timeout, 429 and 5xx, with jittered exponential backoff, and sit behind a circuit breaker. Telegram flood limits are honoured and sends never retry in a tight loop.
- Telegram updates are deduplicated by `update_id`.
- The systemd unit in `deploy/` drops all capabilities, makes the filesystem read-only except the state directory and denies privileged system calls.

See [SECURITY.md](SECURITY.md) for reporting.

## Development

```bash
pip install -r requirements-dev.txt && pip install --no-deps -e .
ruff check . && ruff format --check . && mypy && pytest
```

See [CONTRIBUTING.md](CONTRIBUTING.md) and [CHANGELOG.md](CHANGELOG.md).

## Licence

MIT. See [LICENSE](LICENSE).
