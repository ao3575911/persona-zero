"""Telegram handlers. Private chats only. Every failure ends in a safe, plain message."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from telegram import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, Message, Update
from telegram.constants import ChatAction
from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter, TelegramError
from telegram.ext import (
    Application,
    ApplicationBuilder,
    ApplicationHandlerStop,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    TypeHandler,
    filters,
)

from persona_zero import texts
from persona_zero.config import Settings
from persona_zero.errors import (
    CapReached,
    PZError,
    RateLimited,
    SafetyBlock,
)
from persona_zero.llm import GrokClient
from persona_zero.memory import Store
from persona_zero.personas import Persona, PersonaLibrary
from persona_zero.ratelimit import SlidingWindowLimiter
from persona_zero.safety import check_input, check_output, sanitize_output

log = logging.getLogger(__name__)
Ctx = ContextTypes.DEFAULT_TYPE

SEND_ATTEMPTS = 3
MAX_FLOOD_WAIT_SECONDS = 60.0


async def send_with_retry[T](
    factory: Callable[[], Awaitable[T]],
    *,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    attempts: int = SEND_ATTEMPTS,
) -> T | None:
    """Call a Telegram send. Honours flood limits, retries transient errors, never loops hot."""
    for attempt in range(attempts):
        try:
            return await factory()
        except RetryAfter as exc:
            wait = exc.retry_after
            seconds = wait.total_seconds() if hasattr(wait, "total_seconds") else float(wait)
            log.warning("tg_flood", extra={"retry_after": seconds, "attempt": attempt})
            await sleep(min(seconds + 0.5, MAX_FLOOD_WAIT_SECONDS))
        except (BadRequest, Forbidden) as exc:
            log.warning("tg_rejected", extra={"error_class": type(exc).__name__})
            return None
        except NetworkError as exc:
            log.warning("tg_network", extra={"error_class": type(exc).__name__, "attempt": attempt})
            await sleep(min(0.5 * 2**attempt, 4.0))
        except TelegramError as exc:
            log.error("tg_error", extra={"error_class": type(exc).__name__})
            return None
    return None


class PersonaZeroBot:
    def __init__(
        self,
        settings: Settings,
        store: Store,
        library: PersonaLibrary,
        llm: GrokClient,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.s = settings
        self.store = store
        self.library = library
        self.llm = llm
        self._sleep = sleep
        self._limiter = SlidingWindowLimiter(settings.rate_limit_per_minute, 60.0)
        self._group_notice = SlidingWindowLimiter(1, 60.0)
        self._inflight: set[int] = set()
        self._semaphore = asyncio.Semaphore(settings.global_concurrency)

    # helpers --------------------------------------------------------------
    async def _db[T](self, fn: Callable[..., T], *args: Any) -> T:
        """Run a blocking SQLite call off the event loop, retrying once on a busy database."""
        try:
            return await asyncio.to_thread(fn, *args)
        except PZError as exc:
            if not exc.retryable:
                raise
            await self._sleep(0.2)
            return await asyncio.to_thread(fn, *args)

    async def _reply(
        self, message: Message, text: str, markup: InlineKeyboardMarkup | None = None
    ) -> None:
        await send_with_retry(
            lambda: message.reply_text(text, reply_markup=markup), sleep=self._sleep
        )

    def _uid(self, user_id: int) -> str:
        return self.s.safety_identifier(user_id)[:11]

    def _picker_markup(self) -> InlineKeyboardMarkup:
        # One button per row so long display names do not wrap against a neighbour.
        rows = [
            [InlineKeyboardButton(p.display_name, callback_data=f"pick:{p.id}")]
            for p in self.library.all()
        ]
        return InlineKeyboardMarkup(rows)

    async def _show_picker(self, message: Message) -> None:
        await self._reply(message, texts.PICKER, self._picker_markup())

    async def _gate(self, update: Update) -> bool:
        """True when the user may proceed (private chat, terms accepted)."""
        message, user = update.effective_message, update.effective_user
        if message is None or user is None:
            return False
        if not await self._db(self.store.accepted_terms, user.id):
            await self._reply(message, texts.NEED_ACCEPT)
            return False
        return True

    # idempotency ----------------------------------------------------------
    async def dedupe(self, update: Update, context: Ctx) -> None:
        claimed = await self._db(self.store.claim_update, update.update_id)
        if not claimed:
            log.info("duplicate_update", extra={"update_id": update.update_id})
            raise ApplicationHandlerStop

    # commands -------------------------------------------------------------
    async def start(self, update: Update, context: Ctx) -> None:
        message, user = update.effective_message, update.effective_user
        if message is None or user is None:
            return
        if await self._db(self.store.accepted_terms, user.id):
            await self._show_picker(message)
            return
        markup = InlineKeyboardMarkup(
            [[InlineKeyboardButton(texts.ACCEPT_BUTTON, callback_data="accept")]]
        )
        await self._reply(message, texts.ACCEPT_PROMPT, markup)

    async def help(self, update: Update, context: Ctx) -> None:
        if update.effective_message:
            await self._reply(update.effective_message, texts.HELP)

    async def terms(self, update: Update, context: Ctx) -> None:
        if update.effective_message:
            await self._reply(update.effective_message, texts.TERMS)

    async def support(self, update: Update, context: Ctx) -> None:
        if update.effective_message:
            await self._reply(update.effective_message, texts.SUPPORT)

    async def persona(self, update: Update, context: Ctx) -> None:
        if await self._gate(update) and update.effective_message:
            await self._show_picker(update.effective_message)

    async def who(self, update: Update, context: Ctx) -> None:
        message, user = update.effective_message, update.effective_user
        if message is None or user is None or not await self._gate(update):
            return
        current = await self._current_persona(user.id)
        if current is None:
            await self._reply(message, texts.NEED_PERSONA)
            return
        await self._reply(message, self._intro(current, short=True))

    async def reset(self, update: Update, context: Ctx) -> None:
        message, user = update.effective_message, update.effective_user
        if message is None or user is None or not await self._gate(update):
            return
        current = await self._current_persona(user.id)
        if current is None:
            await self._reply(message, texts.NEED_PERSONA)
            return
        await self._db(self.store.clear_history, user.id, current.id)
        await self._reply(message, f"Memory cleared for {current.display_name}.")

    async def forget(self, update: Update, context: Ctx) -> None:
        message = update.effective_message
        if message is None:
            return
        markup = InlineKeyboardMarkup(
            [[InlineKeyboardButton("Delete everything", callback_data="forget:yes")]]
        )
        await self._reply(message, texts.FORGET_CONFIRM, markup)

    async def group_notice(self, update: Update, context: Ctx) -> None:
        message, chat = update.effective_message, update.effective_chat
        if message is None or chat is None:
            return
        allowed, _ = self._group_notice.check(chat.id)
        if allowed:
            await self._reply(message, texts.PRIVATE_ONLY)

    async def unsupported(self, update: Update, context: Ctx) -> None:
        if update.effective_message:
            await self._reply(update.effective_message, texts.UNSUPPORTED)

    # callbacks ------------------------------------------------------------
    async def callback(self, update: Update, context: Ctx) -> None:
        query, user = update.callback_query, update.effective_user
        if query is None or user is None or query.data is None or query.message is None:
            return
        await send_with_retry(query.answer, sleep=self._sleep)
        message = query.message
        if not isinstance(message, Message):
            return
        action, _, arg = query.data.partition(":")
        if action == "accept":
            await self._db(self.store.accept_terms, user.id)
            await self._show_picker(message)
        elif action == "forget" and arg == "yes":
            await self._db(self.store.forget_user, user.id)
            await self._reply(message, texts.FORGOTTEN)
        elif action in {"pick", "ok"}:
            if not await self._db(self.store.accepted_terms, user.id):
                await self._reply(message, texts.NEED_ACCEPT)
                return
            persona = self.library.get(arg)
            if persona is None:
                await self._reply(message, texts.GONE)
            elif persona.is_parody and action == "pick":
                markup = InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                "I understand, continue", callback_data=f"ok:{persona.id}"
                            )
                        ]
                    ]
                )
                await self._reply(message, self._intro(persona), markup)
            else:
                await self._db(self.store.set_persona, user.id, persona.id)
                await self._reply(message, self._intro(persona, chosen=True))

    def _intro(self, persona: Persona, *, chosen: bool = False, short: bool = False) -> str:
        lines = [persona.display_name, persona.tagline]
        if persona.is_parody and persona.parody_label:
            lines.append(persona.parody_label)
        if chosen and not short:
            lines.append("Send a message to begin.")
            if persona.example_openers:
                lines.append(f"Try: {persona.example_openers[0]}")
        return "\n".join(lines)

    async def _current_persona(self, user_id: int) -> Persona | None:
        pid = await self._db(self.store.get_persona, user_id)
        return self.library.get(pid) if pid else None

    # chat -----------------------------------------------------------------
    async def text(self, update: Update, context: Ctx) -> None:
        message, user = update.effective_message, update.effective_user
        if message is None or user is None or message.text is None:
            return
        if not await self._gate(update):
            return
        persona = await self._current_persona(user.id)
        if persona is None:
            await self._show_picker(message)
            return
        try:
            await self._turn(message, user.id, persona, message.text)
        except PZError as exc:
            log.warning("turn_failed", extra={"error_class": exc.code, "user": self._uid(user.id)})
            await self._reply(message, exc.user_message)
        except Exception:
            log.exception("turn_crashed", extra={"user": self._uid(user.id)})
            await self._reply(message, texts.UNAVAILABLE_FALLBACK)

    async def _turn(self, message: Message, user_id: int, persona: Persona, text: str) -> None:
        allowed, _ = self._limiter.check(user_id)
        if not allowed:
            raise RateLimited("window")
        if user_id in self._inflight:
            await self._reply(message, texts.BUSY)
            return
        self._inflight.add(user_id)
        try:
            await self._process(message, user_id, persona, text)
        finally:
            self._inflight.discard(user_id)

    async def _process(self, message: Message, user_id: int, persona: Persona, text: str) -> None:
        verdict = check_input(text, max_chars=self.s.max_input_chars, parody=persona.is_parody)
        if not verdict.allowed:
            log.info("input_blocked", extra={"reason": verdict.reason, "user": self._uid(user_id)})
            await self._reply(message, verdict.reply)
            return
        messages_today, tokens_today = await self._db(self.store.usage_today, user_id)
        if messages_today >= self.s.free_daily_messages:
            raise CapReached("messages")
        if tokens_today >= self.s.daily_token_budget_per_user:
            raise CapReached("tokens")
        history = await self._db(
            self.store.history, user_id, persona.id, self.s.history_token_budget
        )
        payload = [
            {"role": "system", "content": persona.system_message()},
            *history,
            {"role": "user", "content": text},
        ]
        await send_with_retry(
            lambda: message.chat.send_action(ChatAction.TYPING), sleep=self._sleep
        )
        started = time.monotonic()
        async with self._semaphore:
            completion = await self.llm.chat(payload, self.s.safety_identifier(user_id))
        out = check_output(completion.text, parody=persona.is_parody)
        if not out.allowed:
            log.warning("output_blocked", extra={"reason": out.reason, "user": self._uid(user_id)})
            raise SafetyBlock(out.reason)
        reply = sanitize_output(completion.text)
        await self._db(self.store.add_turn, user_id, persona.id, text, reply)
        await self._db(
            self.store.add_usage, user_id, completion.prompt_tokens, completion.completion_tokens
        )
        log.info(
            "turn_ok",
            extra={
                "user": self._uid(user_id),
                "persona": persona.id,
                "prompt_tokens": completion.prompt_tokens,
                "cached_tokens": completion.cached_tokens,
                "completion_tokens": completion.completion_tokens,
                "latency_ms": int((time.monotonic() - started) * 1000),
            },
        )
        await self._reply(message, reply)

    # errors ---------------------------------------------------------------
    async def on_error(self, update: object, context: Ctx) -> None:
        err = context.error
        log.error(
            "unhandled_error",
            extra={"error_class": type(err).__name__},
            exc_info=(type(err), err, err.__traceback__) if err else None,
        )
        if isinstance(update, Update) and update.effective_message:
            await self._reply(update.effective_message, texts.UNAVAILABLE_FALLBACK)


def register(app: Application, bot: PersonaZeroBot) -> None:  # type: ignore[type-arg]
    private = filters.ChatType.PRIVATE
    app.add_handler(TypeHandler(Update, bot.dedupe), group=-1)
    for name, fn in (
        ("start", bot.start),
        ("help", bot.help),
        ("persona", bot.persona),
        ("who", bot.who),
        ("reset", bot.reset),
        ("forget", bot.forget),
        ("terms", bot.terms),
        ("support", bot.support),
    ):
        app.add_handler(CommandHandler(name, fn, filters=private))
    app.add_handler(CallbackQueryHandler(bot.callback, pattern=r"^(accept|pick:|ok:|forget:)"))
    app.add_handler(MessageHandler(private & filters.TEXT & ~filters.COMMAND, bot.text))
    app.add_handler(MessageHandler(private & ~filters.TEXT & ~filters.COMMAND, bot.unsupported))
    app.add_handler(MessageHandler(~private & (filters.COMMAND | filters.TEXT), bot.group_notice))
    app.add_error_handler(bot.on_error)


def build_application(
    settings: Settings, store: Store, library: PersonaLibrary, llm: GrokClient
) -> Application:  # type: ignore[type-arg]
    async def _shutdown(_: Application) -> None:  # type: ignore[type-arg]
        await llm.aclose()
        store.close()

    async def _install_menu(application: Application) -> None:  # type: ignore[type-arg]
        try:
            await application.bot.set_my_commands(
                [BotCommand(name, description) for name, description in texts.BOT_COMMANDS]
            )
        except Exception:
            log.exception("set_my_commands_failed")

    app = (
        ApplicationBuilder()
        .token(settings.bot_token)
        .concurrent_updates(settings.global_concurrency * 4)
        .read_timeout(30)
        .post_init(_install_menu)
        .post_shutdown(_shutdown)
        .build()
    )
    register(app, PersonaZeroBot(settings, store, library, llm))
    return app


def webhook_path(settings: Settings) -> str:
    """A path derived from secrets by hashing, so the bot token never appears in a URL."""
    return hashlib.sha256(f"{settings.safety_salt}:{settings.bot_token}".encode()).hexdigest()[:32]


def run(settings: Settings, store: Store, library: PersonaLibrary, llm: GrokClient) -> None:
    app = build_application(settings, store, library, llm)
    allowed = [Update.MESSAGE, Update.CALLBACK_QUERY]
    if settings.webhook_url:
        path = webhook_path(settings)
        app.run_webhook(
            listen=settings.webhook_listen,
            port=settings.webhook_port,
            url_path=path,
            webhook_url=f"{settings.webhook_url.rstrip('/')}/{path}",
            secret_token=settings.webhook_secret,
            allowed_updates=allowed,
            drop_pending_updates=False,
        )
    else:
        app.run_polling(allowed_updates=allowed, drop_pending_updates=False)
