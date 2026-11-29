"""xAI Grok client: bounded retries with jittered backoff, circuit breaker, no secret logging."""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import httpx

from persona_zero.config import Settings
from persona_zero.errors import (
    CircuitOpen,
    PZError,
    XaiAuthError,
    XaiClientError,
    XaiRateLimited,
    XaiSafetyRefusal,
    XaiServerError,
    XaiTimeout,
)

log = logging.getLogger(__name__)

MAX_BACKOFF_SECONDS = 8.0
MAX_RETRY_AFTER_SECONDS = 30.0


@dataclass(frozen=True)
class Completion:
    text: str
    prompt_tokens: int
    cached_tokens: int
    completion_tokens: int


class CircuitBreaker:
    """Closed -> open after N consecutive failures -> half-open after cooldown (one probe)."""

    def __init__(
        self,
        threshold: int,
        cooldown_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._threshold = threshold
        self._cooldown = cooldown_seconds
        self._clock = clock
        self._failures = 0
        self._opened_at: float | None = None
        self._probing = False

    @property
    def state(self) -> str:
        if self._opened_at is None:
            return "closed"
        if self._clock() - self._opened_at >= self._cooldown:
            return "half_open"
        return "open"

    def allow(self) -> bool:
        state = self.state
        if state == "closed":
            return True
        if state == "half_open" and not self._probing:
            self._probing = True
            return True
        return False

    def success(self) -> None:
        self._failures = 0
        self._opened_at = None
        self._probing = False

    def failure(self) -> None:
        self._failures += 1
        self._probing = False
        if self._failures >= self._threshold or self._opened_at is not None:
            self._opened_at = self._clock()


class GrokClient:
    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        jitter: Callable[[], float] = random.random,
        breaker: CircuitBreaker | None = None,
    ) -> None:
        self._s = settings
        self._sleep = sleep
        self._jitter = jitter
        self.breaker = breaker or CircuitBreaker(
            settings.breaker_threshold, settings.breaker_cooldown_seconds
        )
        self._http = httpx.AsyncClient(
            base_url=settings.xai_base_url,
            timeout=httpx.Timeout(settings.xai_timeout_seconds),
            headers={"Authorization": f"Bearer {settings.xai_api_key}"},
            transport=transport,
            follow_redirects=False,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    def _backoff(self, attempt: int, retry_after: float | None) -> float:
        if retry_after is not None:
            return float(min(max(retry_after, 0.0), MAX_RETRY_AFTER_SECONDS))
        base = min(0.5 * (2**attempt), MAX_BACKOFF_SECONDS)
        return float(base * (0.5 + self._jitter() / 2))

    def _payload(self, messages: list[dict[str, str]], safety_identifier: str) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": self._s.xai_model,
            "messages": messages,
            "max_completion_tokens": self._s.max_output_tokens,
            "safety_identifier": safety_identifier,
            "stream": False,
            "reasoning_effort": self._s.xai_reasoning_effort,
        }
        return body

    async def chat(self, messages: list[dict[str, str]], safety_identifier: str) -> Completion:
        payload = self._payload(messages, safety_identifier)
        last: PZError | None = None
        for attempt in range(self._s.xai_max_retries + 1):
            if not self.breaker.allow():
                raise CircuitOpen("breaker open")
            try:
                completion = await self._once(payload)
            except PZError as exc:
                last = exc
                if isinstance(exc, XaiAuthError | XaiClientError | XaiSafetyRefusal):
                    self.breaker.success()  # the service answered; this is not a health signal
                    raise
                self.breaker.failure()
                log.warning("xai_call_failed", extra={"error_class": exc.code, "attempt": attempt})
                if attempt >= self._s.xai_max_retries or not exc.retryable:
                    raise
                retry_after = exc.retry_after if isinstance(exc, XaiRateLimited) else None
                await self._sleep(self._backoff(attempt, retry_after))
                continue
            self.breaker.success()
            return completion
        raise last or XaiServerError("exhausted")

    async def _once(self, payload: dict[str, Any]) -> Completion:
        try:
            resp = await self._http.post("/chat/completions", json=payload)
        except httpx.TimeoutException as exc:
            raise XaiTimeout(type(exc).__name__) from exc
        except httpx.TransportError as exc:
            raise XaiServerError(type(exc).__name__) from exc
        status = resp.status_code
        if status == 429:
            raise XaiRateLimited("429", retry_after=_parse_retry_after(resp))
        if status >= 500:
            raise XaiServerError(str(status))
        if status in (401, 403):
            raise XaiAuthError(str(status))
        if status >= 400:
            raise XaiClientError(str(status))
        try:
            data = resp.json()
            choice = data["choices"][0]
            text = (choice["message"].get("content") or "").strip()
            usage = data.get("usage") or {}
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
            raise XaiServerError("malformed_response") from exc
        if choice.get("finish_reason") == "content_filter":
            raise XaiSafetyRefusal("content_filter")
        if not text:
            raise XaiClientError("empty_completion")
        details = usage.get("prompt_tokens_details") or {}
        return Completion(
            text=text,
            prompt_tokens=int(usage.get("prompt_tokens", 0) or 0),
            cached_tokens=int(details.get("cached_tokens", 0) or 0),
            completion_tokens=int(usage.get("completion_tokens", 0) or 0),
        )

    async def ping(self) -> bool:
        """Cheap authenticated reachability check used by `pz doctor --online`."""
        resp = await self._http.get("/models")
        return resp.status_code == 200


def _parse_retry_after(resp: httpx.Response) -> float | None:
    raw = resp.headers.get("retry-after")
    if raw is None:
        return None
    try:
        return float(raw)
    except ValueError:
        return None
