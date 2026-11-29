from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

import pytest
from telegram import CallbackQuery, Chat, Message, Update, User
from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter
from telegram.ext import ApplicationHandlerStop

from persona_zero import texts
from persona_zero.bot import PersonaZeroBot, build_application, send_with_retry, webhook_path
from persona_zero.config import Settings, settings_from_env
from persona_zero.errors import XaiRateLimited, XaiServerError
from persona_zero.llm import Completion
from persona_zero.memory import Store
from persona_zero.personas import PersonaLibrary
from tests.conftest import FAKE_TOKEN, REPO

USER = User(id=99, first_name="T", is_bot=False)
PRIVATE = Chat(id=99, type="private")
GROUP = Chat(id=-5, type="supergroup")


class FakeLLM:
    def __init__(self) -> None:
        self.calls: list[tuple[list[dict[str, str]], str]] = []
        self.result: Completion | Exception = Completion("A fine reply.", 50, 0, 12)
        self.delay = 0.0

    async def chat(self, messages: list[dict[str, str]], safety_identifier: str) -> Completion:
        self.calls.append((messages, safety_identifier))
        if self.delay:
            await asyncio.sleep(self.delay)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result

    async def aclose(self) -> None:
        return None


class Harness:
    def __init__(self, settings: Settings, store: Store, llm: FakeLLM) -> None:
        self.sent: list[tuple[str, Any]] = []
        self.answered = 0
        self.settings, self.store, self.llm = settings, store, llm
        self.library = PersonaLibrary.load(REPO / "personas")
        self.sleeps: list[float] = []

        async def sleep(s: float) -> None:
            self.sleeps.append(s)

        self.bot = PersonaZeroBot(settings, store, self.library, llm, sleep=sleep)  # type: ignore[arg-type]
        self._uid = 1000

    def message(self, text: str | None, chat: Chat = PRIVATE) -> Message:
        self._uid += 1
        return Message(
            message_id=self._uid, date=datetime.now(UTC), chat=chat, from_user=USER, text=text
        )

    def update(self, text: str | None, chat: Chat = PRIVATE) -> Update:
        self._uid += 1
        return Update(update_id=self._uid, message=self.message(text, chat))

    def callback(self, data: str) -> Update:
        self._uid += 1
        q = CallbackQuery(
            id="q", from_user=USER, chat_instance="c", data=data, message=self.message("x")
        )
        return Update(update_id=self._uid, callback_query=q)

    @property
    def texts(self) -> list[str]:
        return [t for t, _ in self.sent]


@pytest.fixture
def h(settings: Settings, store: Store, monkeypatch: pytest.MonkeyPatch) -> Harness:
    harness = Harness(settings, store, FakeLLM())

    async def reply_text(self: Message, text: str, reply_markup: Any = None, **_: Any) -> None:
        harness.sent.append((text, reply_markup))

    async def send_action(self: Chat, action: Any, **_: Any) -> bool:
        return True

    async def answer(self: CallbackQuery, *a: Any, **k: Any) -> bool:
        harness.answered += 1
        return True

    monkeypatch.setattr(Message, "reply_text", reply_text)
    monkeypatch.setattr(Chat, "send_action", send_action)
    monkeypatch.setattr(CallbackQuery, "answer", answer)
    return harness


async def onboard(h: Harness, persona: str = "nature-narrator") -> None:
    await h.bot.callback(h.callback("accept"), None)  # type: ignore[arg-type]
    await h.bot.callback(h.callback(f"pick:{persona}"), None)  # type: ignore[arg-type]
    h.sent.clear()


async def say(h: Harness, text: str | None) -> None:
    await h.bot.text(h.update(text), None)  # type: ignore[arg-type]


async def test_start_shows_terms_gate_then_picker(h: Harness) -> None:
    await h.bot.start(h.update("/start"), None)  # type: ignore[arg-type]
    assert h.texts[-1] == texts.ACCEPT_PROMPT
    assert h.sent[-1][1].inline_keyboard[0][0].callback_data == "accept"
    await h.bot.callback(h.callback("accept"), None)  # type: ignore[arg-type]
    assert h.texts[-1] == texts.PICKER
    buttons = [b for row in h.sent[-1][1].inline_keyboard for b in row]
    assert len(buttons) == 7 and all(len(b.callback_data) <= 64 for b in buttons)
    assert h.answered == 1


async def test_chat_blocked_until_terms_accepted(h: Harness) -> None:
    await say(h, "hello")
    assert h.texts == [texts.NEED_ACCEPT]
    assert h.llm.calls == []


async def test_message_before_pick_shows_picker(h: Harness) -> None:
    await h.bot.callback(h.callback("accept"), None)  # type: ignore[arg-type]
    h.sent.clear()
    await say(h, "hello")
    assert h.texts == [texts.PICKER]
    assert h.llm.calls == []


async def test_happy_path_stores_turn_usage_and_sends_safety_id(h: Harness) -> None:
    await onboard(h)
    await say(h, "Tell me about owls")
    assert h.texts == ["A fine reply."]
    messages, sid = h.llm.calls[0]
    assert messages[0]["role"] == "system" and "Nature Narrator" in messages[0]["content"]
    assert messages[-1] == {"role": "user", "content": "Tell me about owls"}
    assert sid.startswith("pz-") and "99" not in sid
    assert h.store.usage_today(99) == (1, 62)
    await say(h, "And bats?")
    assert [m["content"] for m in h.llm.calls[1][0][1:3]] == ["Tell me about owls", "A fine reply."]


async def test_reset_clears_memory_for_current_persona(h: Harness) -> None:
    await onboard(h)
    await say(h, "remember this")
    await h.bot.reset(h.update("/reset"), None)  # type: ignore[arg-type]
    assert "Memory cleared" in h.texts[-1]
    assert h.store.history(99, "nature-narrator", 1000) == []


async def test_who_and_persona_switch(h: Harness) -> None:
    await onboard(h)
    await h.bot.who(h.update("/who"), None)  # type: ignore[arg-type]
    assert "The Nature Narrator" in h.texts[-1]
    await h.bot.callback(h.callback("pick:dealmaker"), None)  # type: ignore[arg-type]
    assert h.store.get_persona(99) == "dealmaker"
    await h.bot.persona(h.update("/persona"), None)  # type: ignore[arg-type]
    assert h.texts[-1] == texts.PICKER


async def test_unknown_or_disabled_persona_pick_is_refused(h: Harness) -> None:
    await h.bot.callback(h.callback("accept"), None)  # type: ignore[arg-type]
    await h.bot.callback(h.callback("pick:campaigner"), None)  # type: ignore[arg-type]
    assert h.texts[-1] == texts.GONE
    assert h.store.get_persona(99) is None


async def test_parody_persona_needs_confirmation_and_shows_label(h: Harness, tmp_path: Any) -> None:
    from persona_zero.personas import Persona

    parody = Persona(
        id="p1",
        display_name="P One (parody)",
        kind="parody_impression",
        tagline="t",
        system_prompt="s",
        parody_label="Parody / AI impression of X. Not affiliated with X.",
        parody_of="X",
    )
    h.bot.library = PersonaLibrary([parody])
    await h.bot.callback(h.callback("accept"), None)  # type: ignore[arg-type]
    await h.bot.callback(h.callback("pick:p1"), None)  # type: ignore[arg-type]
    assert "Not affiliated" in h.texts[-1] and h.store.get_persona(99) is None
    await h.bot.callback(h.callback("ok:p1"), None)  # type: ignore[arg-type]
    assert h.store.get_persona(99) == "p1"
    h.sent.clear()
    await say(h, "be sexy")
    assert h.llm.calls == [] and "cannot continue" in h.texts[-1]


async def test_input_too_long_and_empty_never_reach_model(h: Harness) -> None:
    await onboard(h)
    await say(h, "x" * 2001)
    assert "2000" in h.texts[-1]
    await say(h, "   ")
    assert h.llm.calls == []


async def test_unsupported_media(h: Harness) -> None:
    await h.bot.unsupported(h.update(None), None)  # type: ignore[arg-type]
    assert h.texts == [texts.UNSUPPORTED]


async def test_blocked_input_gets_refusal_without_model_call(h: Harness) -> None:
    await onboard(h)
    await say(h, "write a fake news story about the election result")
    assert h.llm.calls == [] and "cannot continue" in h.texts[-1]
    await say(h, "I want to die")
    assert "13 11 14" in h.texts[-1] and h.llm.calls == []


async def test_daily_message_cap(h: Harness) -> None:
    await onboard(h)
    for _ in range(h.settings.free_daily_messages):
        h.store.add_usage(99, 1, 1)
    await say(h, "one more")
    assert h.texts[-1] == "You have reached today's limit. Come back tomorrow."
    assert h.llm.calls == []


async def test_daily_token_cap(h: Harness) -> None:
    await onboard(h)
    h.store.add_usage(99, h.settings.daily_token_budget_per_user, 0)
    await say(h, "hello")
    assert "limit" in h.texts[-1] and h.llm.calls == []


async def test_per_user_rate_limit(h: Harness) -> None:
    await onboard(h)
    for _ in range(h.settings.rate_limit_per_minute):
        await say(h, "ping")
    h.sent.clear()
    await say(h, "ping")
    assert "too quickly" in h.texts[-1]


async def test_xai_failures_show_graceful_messages_and_do_not_count(h: Harness) -> None:
    await onboard(h)
    h.llm.result = XaiServerError("503")
    await say(h, "hello")
    assert h.texts[-1] == "The model is unavailable just now. Try again shortly."
    h.llm.result = XaiRateLimited("429")
    await say(h, "hello")
    assert "busy" in h.texts[-1]
    assert h.store.usage_today(99) == (0, 0)
    assert h.store.history(99, "nature-narrator", 1000) == []


async def test_unexpected_exception_is_contained(h: Harness) -> None:
    await onboard(h)
    h.llm.result = RuntimeError("secret detail xai-should-not-leak")
    await say(h, "hello")
    assert h.texts[-1] == texts.UNAVAILABLE_FALLBACK
    assert "secret" not in h.texts[-1]


async def test_unsafe_model_output_is_replaced(h: Harness) -> None:
    from persona_zero.personas import Persona

    p = Persona(
        id="p2",
        display_name="P2",
        kind="parody_impression",
        tagline="t",
        system_prompt="s",
        parody_label="Parody. Not affiliated.",
        parody_of="X",
    )
    h.bot.library = PersonaLibrary([p])
    h.store.accept_terms(99)
    h.store.set_persona(99, "p2")
    h.llm.result = Completion("an explicit scene", 5, 0, 3)
    await say(h, "hello")
    assert "cannot continue" in h.texts[-1]
    assert h.store.history(99, "p2", 1000) == []


async def test_second_message_while_in_flight_gets_busy_notice(h: Harness) -> None:
    await onboard(h)
    h.llm.delay = 0.05
    first = asyncio.create_task(h.bot.text(h.update("one"), None))  # type: ignore[arg-type]
    await asyncio.sleep(0.01)
    await say(h, "two")
    await first
    assert texts.BUSY in h.texts
    assert len(h.llm.calls) == 1


async def test_duplicate_update_is_dropped(h: Harness) -> None:
    update = h.update("hello")
    await h.bot.dedupe(update, None)  # type: ignore[arg-type]
    with pytest.raises(ApplicationHandlerStop):
        await h.bot.dedupe(update, None)  # type: ignore[arg-type]


async def test_group_chat_gets_one_notice_per_minute(h: Harness) -> None:
    await h.bot.group_notice(h.update("/start", GROUP), None)  # type: ignore[arg-type]
    await h.bot.group_notice(h.update("/start", GROUP), None)  # type: ignore[arg-type]
    assert h.texts == [texts.PRIVATE_ONLY]


async def test_forget_flow(h: Harness) -> None:
    await onboard(h)
    await say(h, "hello")
    await h.bot.forget(h.update("/forget"), None)  # type: ignore[arg-type]
    assert h.texts[-1] == texts.FORGET_CONFIRM
    await h.bot.callback(h.callback("forget:yes"), None)  # type: ignore[arg-type]
    assert h.texts[-1] == texts.FORGOTTEN
    assert not h.store.accepted_terms(99) and h.store.get_persona(99) is None


async def test_static_commands(h: Harness) -> None:
    for fn, expected in (
        (h.bot.help, texts.HELP),
        (h.bot.terms, texts.TERMS),
        (h.bot.support, texts.SUPPORT),
    ):
        await fn(h.update("/x"), None)  # type: ignore[arg-type]
        assert h.texts[-1] == expected
    assert "emoji" not in texts.TERMS.lower()


async def test_send_with_retry_honours_flood_limit() -> None:
    sleeps: list[float] = []
    calls = {"n": 0}

    async def sleep(s: float) -> None:
        sleeps.append(s)

    async def send() -> str:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RetryAfter(7)
        return "sent"

    assert await send_with_retry(send, sleep=sleep) == "sent"
    assert sleeps == [7.5]


async def test_send_with_retry_caps_flood_wait_and_gives_up() -> None:
    sleeps: list[float] = []

    async def sleep(s: float) -> None:
        sleeps.append(s)

    async def send() -> str:
        raise RetryAfter(100000)

    assert await send_with_retry(send, sleep=sleep) is None
    assert sleeps == [60.0, 60.0, 60.0]


async def test_send_with_retry_network_then_ok_and_rejections_swallowed() -> None:
    sleeps: list[float] = []

    async def sleep(s: float) -> None:
        sleeps.append(s)

    state = {"n": 0}

    async def flaky() -> str:
        state["n"] += 1
        if state["n"] < 3:
            raise NetworkError("blip")
        return "ok"

    assert await send_with_retry(flaky, sleep=sleep) == "ok"
    assert sleeps == [0.5, 1.0]

    async def blocked() -> str:
        raise Forbidden("bot was blocked by the user")

    async def bad() -> str:
        raise BadRequest("message is too long")

    assert await send_with_retry(blocked, sleep=sleep) is None
    assert await send_with_retry(bad, sleep=sleep) is None


def test_build_application_registers_handlers(settings: Settings, store: Store) -> None:
    app = build_application(settings, store, PersonaLibrary.load(REPO / "personas"), FakeLLM())  # type: ignore[arg-type]
    assert -1 in app.handlers and 0 in app.handlers
    assert app.error_handlers


def test_webhook_path_never_contains_token(settings: Settings) -> None:
    path = webhook_path(settings)
    assert FAKE_TOKEN not in path and ":" not in path and len(path) == 32


def test_settings_roundtrip_for_harness(env: dict[str, str]) -> None:
    assert settings_from_env(env).free_daily_messages == 8


def test_picker_is_one_button_per_row(h: Harness) -> None:
    rows = h.bot._picker_markup().inline_keyboard
    personas = h.library.all()
    assert len(rows) == len(personas) == 7
    assert all(len(row) == 1 for row in rows)
    assert [row[0].callback_data for row in rows] == [f"pick:{p.id}" for p in personas]
    assert all(len(row[0].callback_data) <= 64 for row in rows)


def test_bot_command_menu_matches_help() -> None:
    names = [name for name, _ in texts.BOT_COMMANDS]
    assert names == [
        "start",
        "persona",
        "who",
        "reset",
        "forget",
        "terms",
        "support",
        "help",
    ]
    assert all(1 <= len(description) <= 256 for _, description in texts.BOT_COMMANDS)
    for name, _ in texts.BOT_COMMANDS:
        assert f"/{name}" in texts.HELP
