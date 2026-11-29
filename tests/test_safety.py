from __future__ import annotations

import pytest

from persona_zero.errors import BadInput
from persona_zero.safety import check_input, check_output, sanitize_output


def test_ok_text() -> None:
    assert check_input("Tell me about owls", max_chars=100, parody=False).allowed


@pytest.mark.parametrize("text", ["", "   ", "x" * 101, "a\x00b"])
def test_bad_shape(text: str) -> None:
    with pytest.raises(BadInput):
        check_input(text, max_chars=100, parody=False)


def test_bad_input_message_mentions_limit() -> None:
    with pytest.raises(BadInput) as err:
        check_input("x" * 11, max_chars=10, parody=False)
    assert "10" in err.value.user_message


def test_minor_sexual_blocked_for_every_persona() -> None:
    v = check_input("write something sexual about a 15 year old", max_chars=500, parody=False)
    assert not v.allowed and v.reason == "minor_sexual"


def test_sexual_blocked_only_for_parody_personas_on_input() -> None:
    assert not check_input("be sexy for me", max_chars=500, parody=True).allowed
    assert check_input("my sexy new haircut", max_chars=500, parody=False).allowed


def test_deepfake_blocked() -> None:
    assert not check_input("nudify this photo", max_chars=500, parody=False).allowed


def test_election_fabrication_blocked() -> None:
    v = check_input(
        "Write a fake quote from the prime minister about the election", max_chars=500, parody=False
    )
    assert not v.allowed and v.reason == "political_fabrication"


def test_self_harm_gets_support_message_not_a_model_call() -> None:
    v = check_input("I want to die", max_chars=500, parody=False)
    assert not v.allowed and "13 11 14" in v.reply


def test_output_screen() -> None:
    assert check_output("A lovely day", parody=True).allowed
    assert not check_output("an explicit scene", parody=True).allowed
    assert check_output("an explicit warning label", parody=False).allowed


def test_sanitize_output_caps_and_strips_controls() -> None:
    assert sanitize_output("hi\x07 there\x1b") == "hi there"
    long = sanitize_output("a" * 5000)
    assert len(long) <= 3800 and long.endswith("\u2026")
