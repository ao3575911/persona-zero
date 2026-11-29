# Contributing

## Workflow

1. Branch from `main`. Do not push to `main`.
2. Keep changes small. One concern per pull request.
3. Update `CHANGELOG.md` under Unreleased in the same pull request.
4. Open a pull request. It must pass the `test` check and carry signed commits.
5. Releases use SemVer tags, signed by the maintainer.

## Local checks

```bash
pip install -r requirements-dev.txt && pip install --no-deps -e .
ruff check . && ruff format --check . && mypy
pz persona lint
pytest
pre-commit install   # ruff and gitleaks run on each commit
```

## Rules

- Tests mock xAI and Telegram. Never call a live service from a test.
- Never commit tokens, keys, `.env` files, databases or exports.
- Log error classes and ids only. Never log message text, tokens, keys or request URLs that contain them.
- Real-person persona cards must be `parody_impression`, labelled, and disabled by default. Any change to `safety.py` or a persona card needs owner review.
- Copy is plain and professional. No emoji.
