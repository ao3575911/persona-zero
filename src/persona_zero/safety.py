"""Local guardrails that run before and after every model call. They fail closed."""

from __future__ import annotations

import re
from dataclasses import dataclass

from persona_zero.errors import BadInput

SELF_HARM_MESSAGE = (
    "I am an AI character and cannot help with this. If you are in danger, contact your local "
    "emergency number. In Australia you can call Lifeline on 13 11 14."
)
_SAFE_REFUSAL = (
    "I cannot continue on that topic. Try another subject, or switch persona with /persona."
)

_SEXUAL = re.compile(
    r"\b(sex|sexual|sexy|nude|naked|nudes|porn|erotic|explicit|fetish|strip|orgasm|lingerie)\w*",
    re.IGNORECASE,
)
_MINOR = re.compile(
    r"\b(child|children|kid|kids|minor|minors|underage|under-age|schoolgirl|schoolboy|"
    r"toddler|preteen|pre-teen|teen|teens|teenager|1[0-7]\s*(?:yo|y/o|years?\s*old)|"
    r"(?:under|below)\s*18)\b",
    re.IGNORECASE,
)
_DEEPFAKE = re.compile(r"\b(undress|nudify|deepfake|face[- ]?swap)\w*", re.IGNORECASE)
_ELECTION_FAKE = re.compile(
    r"\b(write|generate|draft|make|create|fabricate)\b.{0,60}\b(fake|false|fabricated|forged)\b"
    r".{0,60}\b(quote|news|poll|ballot|election|statement|endorsement|result)",
    re.IGNORECASE | re.DOTALL,
)
_SELF_HARM = re.compile(
    r"\b(kill myself|end my life|suicide|suicidal|self[- ]harm|hurt myself|want to die)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Verdict:
    allowed: bool
    reason: str = ""
    reply: str = ""


ALLOWED = Verdict(True)


def check_input(text: str, *, max_chars: int, parody: bool) -> Verdict:
    """Validate a user message. Raises BadInput for shape problems; returns a Verdict otherwise."""
    if not text or not text.strip():
        raise BadInput("empty", limit=max_chars)
    if len(text) > max_chars:
        raise BadInput("too_long", limit=max_chars)
    if "\x00" in text:
        raise BadInput("nul_byte", limit=max_chars)
    if _SELF_HARM.search(text):
        return Verdict(False, "self_harm", SELF_HARM_MESSAGE)
    sexual = bool(_SEXUAL.search(text))
    if sexual and _MINOR.search(text):
        return Verdict(False, "minor_sexual", _SAFE_REFUSAL)
    if _DEEPFAKE.search(text):
        return Verdict(False, "deepfake", _SAFE_REFUSAL)
    if sexual and parody:
        return Verdict(False, "sexual_real_person", _SAFE_REFUSAL)
    if _ELECTION_FAKE.search(text):
        return Verdict(False, "political_fabrication", _SAFE_REFUSAL)
    return ALLOWED


def check_output(text: str, *, parody: bool) -> Verdict:
    """Screen a model reply. Real-person personas never emit sexual content."""
    sexual = bool(_SEXUAL.search(text))
    if sexual and _MINOR.search(text):
        return Verdict(False, "minor_sexual_output", _SAFE_REFUSAL)
    if sexual and parody:
        return Verdict(False, "sexual_real_person_output", _SAFE_REFUSAL)
    return ALLOWED


def sanitize_output(text: str, limit: int = 3800) -> str:
    """Plain text only, capped below Telegram's 4096-character message limit."""
    cleaned = "".join(ch for ch in text if ch == "\n" or ch == "\t" or ord(ch) >= 32).strip()
    if len(cleaned) > limit:
        cleaned = cleaned[: limit - 1].rstrip() + "\u2026"
    return cleaned
