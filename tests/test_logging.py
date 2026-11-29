from __future__ import annotations

import io
import json
import logging

from persona_zero.logging_setup import REDACTED, JsonFormatter, redact, setup_logging
from tests.conftest import FAKE_TOKEN, FAKE_XAI_KEY


def _emit(message: str, **extra: object) -> dict[str, str]:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter([FAKE_TOKEN, FAKE_XAI_KEY]))
    logger = logging.getLogger("test.redact")
    logger.handlers[:] = [handler]
    logger.propagate = False
    logger.warning(message, extra=extra)
    return json.loads(stream.getvalue())


def test_token_in_url_is_redacted() -> None:
    out = _emit(f"HTTP Request: POST https://api.telegram.org/bot{FAKE_TOKEN}/getUpdates")
    assert FAKE_TOKEN not in json.dumps(out)
    assert REDACTED in out["event"]


def test_xai_key_and_bearer_redacted_in_extras() -> None:
    out = _emit("call", header=f"Bearer {FAKE_XAI_KEY}", other=FAKE_XAI_KEY)
    blob = json.dumps(out)
    assert FAKE_XAI_KEY not in blob


def test_exception_text_redacted() -> None:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter([FAKE_TOKEN]))
    logger = logging.getLogger("test.exc")
    logger.handlers[:] = [handler]
    logger.propagate = False
    try:
        raise RuntimeError(f"failed for {FAKE_TOKEN}")
    except RuntimeError:
        logger.exception("boom")
    assert FAKE_TOKEN not in stream.getvalue()


def test_redact_patterns_without_known_secret() -> None:
    assert "999999999:ZZZZZZZZZZZZZZZZZZZZZZZZZ" not in redact(
        "x 999999999:ZZZZZZZZZZZZZZZZZZZZZZZZZ"
    )
    assert "xai-abcdefghijk" not in redact("key xai-abcdefghijk")


def test_third_party_loggers_muted() -> None:
    setup_logging("DEBUG", [FAKE_TOKEN])
    assert logging.getLogger("httpx").level == logging.WARNING
    assert logging.getLogger("httpcore").level == logging.WARNING
    assert logging.getLogger("telegram.ext").level == logging.WARNING
