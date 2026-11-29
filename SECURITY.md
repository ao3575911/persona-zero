# Security policy

## Reporting a vulnerability

Report privately through GitHub: Security tab, then "Report a vulnerability". Do not open a public issue and do not include real tokens, keys or private chat text. Expect an acknowledgement within 7 days.

## Supported versions

Only the latest release receives fixes.

## Scope

In scope: secret handling, logging of secrets or message text, input validation, the guardrails in `src/persona_zero/safety.py`, rate and cost caps, and the deployment unit.

Out of scope: abuse of a third party's bot token you obtained yourself, and issues in Telegram or xAI services. Report those to the vendor.

## If a token or key leaks

1. Revoke the Telegram token with @BotFather (`/revoke`) and rotate the xAI key in the console.
2. Replace the value in the env file, then restart the service.
3. Check provider usage for the exposure window.
4. Never remove a leaked value by rewriting shared history without first telling the owner.

## Operating notes

- Keep the env file outside the repository with mode 600. `pz --env-file` refuses anything looser.
- The database stores chat text. Keep it on an encrypted disk, mode 600, and back it up securely. `/forget` and `pz export` support deletion and access requests.
