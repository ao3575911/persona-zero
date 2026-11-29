# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.0] - 2026-11-29

### Added

- Telegram bot on python-telegram-bot 22.x (async): terms and age gate, persona picker, `/persona`, `/who`, `/reset`, `/forget`, `/terms`, `/support`, `/help`.
- xAI Grok client with jittered exponential backoff, a circuit breaker and `safety_identifier` hashing.
- SQLite store with WAL, migrations, per-persona history, usage counters and idempotent update handling.
- Persona YAML library: seven original cards enabled, three parody / AI impression cards disabled, schema linting.
- Local guardrails for input and output, per-user rate limit, daily message and token caps.
- `pz` command line: `run`, `persona list|lint|add`, `doctor`, `migrate`, `export`.
- Redacting JSON logging, mode-checked env files, least-privilege systemd unit.
- CI (lint, type check, tests, persona lint, pip-audit, gitleaks), CodeQL, Dependabot and pre-commit.
- Static landing page in `docs/`, ready for GitHub Pages, with an interactive persona preview.
- Zero-and-mask logomark, replacing the earlier pomegranate concept.

### Changed

- The Telegram persona picker uses one button per row so long names stay readable.
- The bot registers a BotFather command menu at startup.
- GitHub Actions are pinned to commit SHAs: `actions/checkout` 7.0.1, `actions/setup-python` 7.1.0, `gitleaks/gitleaks-action` 3.0.0, and `github/codeql-action` 4.39.5 (init and analyze together).

[Unreleased]: https://github.com/ao3575911/persona-zero/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/ao3575911/persona-zero/releases/tag/v0.1.0
