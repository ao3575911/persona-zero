from __future__ import annotations

import json

import httpx
import pytest

from persona_zero.config import Settings
from persona_zero.errors import (
    CircuitOpen,
    XaiAuthError,
    XaiClientError,
    XaiRateLimited,
    XaiSafetyRefusal,
    XaiServerError,
    XaiTimeout,
)
from persona_zero.llm import CircuitBreaker, GrokClient
from tests.conftest import FAKE_XAI_KEY

OK = {
    "choices": [{"message": {"content": "  Hello there.  "}, "finish_reason": "stop"}],
    "usage": {
        "prompt_tokens": 120,
        "completion_tokens": 9,
        "prompt_tokens_details": {"cached_tokens": 100},
    },
}
MSGS = [{"role": "system", "content": "s"}, {"role": "user", "content": "hi"}]


class Script:
    """A scripted xAI: each call pops the next response or exception."""

    def __init__(self, *steps: object) -> None:
        self.steps = list(steps)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        step = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
        if isinstance(step, Exception):
            raise step
        assert isinstance(step, httpx.Response)
        return step


def client(settings: Settings, script: Script, sleeps: list[float], **kw: object) -> GrokClient:
    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    return GrokClient(
        settings,
        transport=httpx.MockTransport(script),
        sleep=fake_sleep,
        jitter=lambda: 0.0,
        **kw,  # type: ignore[arg-type]
    )


def resp(status: int, body: object = None, headers: dict[str, str] | None = None) -> httpx.Response:
    return httpx.Response(status, json=body if body is not None else {}, headers=headers)


async def test_success_parses_text_and_usage(settings: Settings) -> None:
    script, sleeps = Script(resp(200, OK)), []
    c = client(settings, script, sleeps)
    out = await c.chat(MSGS, "pz-abc")
    assert out.text == "Hello there."
    assert (out.prompt_tokens, out.cached_tokens, out.completion_tokens) == (120, 100, 9)
    assert sleeps == []
    await c.aclose()


async def test_request_shape_and_secrets(settings: Settings) -> None:
    script, sleeps = Script(resp(200, OK)), []
    c = client(settings, script, sleeps)
    await c.chat(MSGS, "pz-abc")
    req = script.requests[0]
    body = json.loads(req.content)
    assert req.url.path.endswith("/chat/completions")
    assert req.headers["authorization"] == f"Bearer {FAKE_XAI_KEY}"
    assert body["model"] == "grok-4.3"
    assert body["reasoning_effort"] == "none"
    assert body["safety_identifier"] == "pz-abc"
    assert body["max_completion_tokens"] == settings.max_output_tokens
    assert FAKE_XAI_KEY not in req.content.decode()
    await c.aclose()


async def test_429_honours_retry_after_then_succeeds(settings: Settings) -> None:
    script = Script(resp(429, headers={"retry-after": "3"}), resp(200, OK))
    sleeps: list[float] = []
    c = client(settings, script, sleeps)
    assert (await c.chat(MSGS, "i")).text == "Hello there."
    assert sleeps == [3.0]
    await c.aclose()


async def test_retry_after_is_capped(settings: Settings) -> None:
    script = Script(resp(429, headers={"retry-after": "9999"}), resp(200, OK))
    sleeps: list[float] = []
    c = client(settings, script, sleeps)
    await c.chat(MSGS, "i")
    assert sleeps == [30.0]
    await c.aclose()


async def test_5xx_retries_with_exponential_backoff_then_gives_up(settings: Settings) -> None:
    script, sleeps = Script(resp(503)), []
    c = client(settings, script, sleeps)
    with pytest.raises(XaiServerError):
        await c.chat(MSGS, "i")
    assert len(script.requests) == settings.xai_max_retries + 1
    assert sleeps == [0.25, 0.5, 1.0]
    await c.aclose()


async def test_timeout_maps_to_xai_timeout(settings: Settings) -> None:
    script, sleeps = Script(httpx.ReadTimeout("slow")), []
    c = client(settings, script, sleeps)
    with pytest.raises(XaiTimeout):
        await c.chat(MSGS, "i")
    assert len(script.requests) == settings.xai_max_retries + 1
    await c.aclose()


async def test_transport_error_is_retryable_server_error(settings: Settings) -> None:
    script, sleeps = Script(httpx.ConnectError("down"), resp(200, OK)), []
    c = client(settings, script, sleeps)
    assert (await c.chat(MSGS, "i")).text
    await c.aclose()


@pytest.mark.parametrize(
    ("status", "exc"),
    [(400, XaiClientError), (404, XaiClientError), (401, XaiAuthError), (403, XaiAuthError)],
)
async def test_non_retryable_errors_fail_fast(
    settings: Settings, status: int, exc: type[Exception]
) -> None:
    script, sleeps = Script(resp(status)), []
    c = client(settings, script, sleeps)
    with pytest.raises(exc):
        await c.chat(MSGS, "i")
    assert len(script.requests) == 1 and sleeps == []
    await c.aclose()


async def test_content_filter_empty_and_malformed(settings: Settings) -> None:
    sleeps: list[float] = []
    filtered = {"choices": [{"message": {"content": "x"}, "finish_reason": "content_filter"}]}
    empty = {"choices": [{"message": {"content": ""}, "finish_reason": "stop"}]}
    for body, exc in ((filtered, XaiSafetyRefusal), (empty, XaiClientError)):
        c = client(settings, Script(resp(200, body)), sleeps)
        with pytest.raises(exc):
            await c.chat(MSGS, "i")
        await c.aclose()
    c = client(settings, Script(httpx.Response(200, text="not json")), sleeps)
    with pytest.raises(XaiServerError):
        await c.chat(MSGS, "i")
    await c.aclose()


async def test_circuit_opens_then_blocks_without_calling_api(settings: Settings) -> None:
    clock = [0.0]
    breaker = CircuitBreaker(2, 30.0, clock=lambda: clock[0])
    script, sleeps = Script(resp(500)), []
    c = client(settings, script, sleeps, breaker=breaker)
    with pytest.raises(CircuitOpen):
        await c.chat(MSGS, "i")  # attempt 1 and 2 fail, attempt 3 is blocked
    calls = len(script.requests)
    assert calls == 2 and breaker.state == "open"
    with pytest.raises(CircuitOpen):
        await c.chat(MSGS, "i")
    assert len(script.requests) == calls
    await c.aclose()


def test_breaker_half_open_probe_and_recovery() -> None:
    clock = [0.0]
    b = CircuitBreaker(2, 10.0, clock=lambda: clock[0])
    b.failure()
    b.failure()
    assert b.state == "open" and not b.allow()
    clock[0] = 11.0
    assert b.state == "half_open"
    assert b.allow() is True
    assert b.allow() is False  # only one probe at a time
    b.failure()  # probe failed: reopen
    assert b.state == "open"
    clock[0] = 25.0
    assert b.allow() is True
    b.success()
    assert b.state == "closed" and b.allow()


async def test_auth_failure_does_not_trip_breaker(settings: Settings) -> None:
    breaker = CircuitBreaker(1, 30.0)
    c = client(settings, Script(resp(401)), [], breaker=breaker)
    with pytest.raises(XaiAuthError):
        await c.chat(MSGS, "i")
    assert breaker.state == "closed"
    await c.aclose()


async def test_ping(settings: Settings) -> None:
    c = client(settings, Script(resp(200, {"data": []})), [])
    assert await c.ping() is True
    await c.aclose()


def test_rate_limited_error_carries_retry_after() -> None:
    assert XaiRateLimited("429", retry_after=2.0).retry_after == 2.0
