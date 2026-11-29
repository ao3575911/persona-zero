# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Telegram bot on python-telegram-bot 22.x (async): terms and age gate, persona picker, `/persona`, `/who`, `/reset`, `/forget`, `/terms`, `/support`, `/help`.
- xAI Grok client with jittered exponential backoff, a circuit breaker and `safety_identifier` hashing.
- SQLite store with WAL, migrations, per-persona history, usage counters and idempotent update handling.
- Persona YAML library: seven original cards enabled, three parody / AI impression cards disabled, schema linting.
- Local guardrails for input and output, per-user rate limit, daily message and token caps.
- `pz` command line: `run`, `persona list|lint|add`, `doctor`, `migrate`, `export`.
- Redacting JSON logging, mode-checked env files, least-privilege systemd unit.
- CI (lint, type check, tests, persona lint, pip-audit, gitleaks), CodeQL, Dependabot and pre-commit.
