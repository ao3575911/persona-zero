"""Error taxonomy. Every failure maps to a stable code and a safe user message."""

from __future__ import annotations


class PZError(Exception):
    """Base class. `code` is logged; `user_message` is the only text shown to a user."""

    code = "internal"
    user_message = "Something went wrong on my side. Please try again in a moment."
    retryable = False

    def __init__(self, detail: str = "") -> None:
        super().__init__(detail or self.code)


class XaiTimeout(PZError):
    code = "xai_timeout"
    user_message = "The voice is taking too long. Try again in a moment."
    retryable = True


class XaiRateLimited(PZError):
    code = "xai_429"
    user_message = "The service is busy. Please wait a moment and try again."
    retryable = True

    def __init__(self, detail: str = "", retry_after: float | None = None) -> None:
        super().__init__(detail)
        self.retry_after = retry_after


class XaiServerError(PZError):
    code = "xai_5xx"
    user_message = "The model is unavailable just now. Try again shortly."
    retryable = True


class XaiClientError(PZError):
    code = "xai_4xx"
    user_message = "I could not complete that reply. Try rephrasing, or send /reset."


class XaiAuthError(PZError):
    code = "xai_auth"
    user_message = "The service is temporarily unavailable. The operator has been notified."


class XaiSafetyRefusal(PZError):
    code = "safety_block"
    user_message = (
        "I cannot continue on that topic. Try another subject, or switch persona with /persona."
    )


class CircuitOpen(PZError):
    code = "circuit_open"
    user_message = "The model is unavailable just now. Try again shortly."


class BadInput(PZError):
    code = "bad_input"
    user_message = (
        "Send a text message under {limit} characters. Files and images are not supported yet."
    )

    def __init__(self, detail: str = "", limit: int = 2000) -> None:
        super().__init__(detail)
        self.user_message = type(self).user_message.format(limit=limit)


class SafetyBlock(PZError):
    code = "safety_block"
    user_message = (
        "I cannot continue on that topic. Try another subject, or switch persona with /persona."
    )


class CapReached(PZError):
    code = "cost_cap"
    user_message = "You have reached today's limit. Come back tomorrow."


class RateLimited(PZError):
    code = "rate_limit"
    user_message = "You are sending messages too quickly. Wait a few seconds and try again."


class DbBusy(PZError):
    code = "db_lock"
    user_message = "Please send that again."
    retryable = True
