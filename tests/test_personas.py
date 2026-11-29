from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from persona_zero.personas import (
    PersonaError,
    PersonaLibrary,
    lint_card,
    lint_directory,
    load_card,
    scaffold_card,
)
from tests.conftest import REPO

PERSONAS = REPO / "personas"


def _card(**over: object) -> dict[str, object]:
    base: dict[str, object] = {
        "id": "test-card",
        "display_name": "Test Card",
        "kind": "original",
        "tagline": "A test.",
        "system_prompt": "Speak plainly.",
    }
    base.update(over)
    return base


def test_shipped_cards_are_valid() -> None:
    assert lint_directory(PERSONAS) == {}


def test_library_ships_seven_original_and_no_parody_by_default() -> None:
    lib = PersonaLibrary.load(PERSONAS)
    assert len(lib) == 7
    assert all(not p.is_parody for p in lib.all())


def test_parody_cards_are_disabled_and_labelled() -> None:
    cards = [load_card(p, PERSONAS) for p in PERSONAS.glob("*.yaml")]
    parody = [c for c in cards if c.is_parody]
    assert len(parody) == 3
    for c in parody:
        assert not c.enabled
        assert c.parody_label and "not affiliated" in c.parody_label.lower()


def test_allow_parody_flag_still_needs_enabled_card(tmp_path: Path) -> None:
    lib = PersonaLibrary.load(PERSONAS, allow_parody=True)
    assert all(not p.is_parody for p in lib.all())


def test_lint_rejects_bad_cards() -> None:
    assert lint_card(_card(id="Bad Id"), Path("."))
    assert lint_card(_card(kind="celebrity"), Path("."))
    assert lint_card(_card(display_name="x" * 41), Path("."))
    assert lint_card(_card(system_prompt=None, system_prompt_file=None), Path("."))
    assert lint_card(_card(system_prompt_file="a.md"), Path("."))
    assert lint_card(_card(forbidden="nope"), Path("."))
    assert lint_card(_card(enabled="yes"), Path("."))
    assert lint_card("not a mapping", Path("."))
    assert lint_card(_card(system_prompt="x" * 4001), Path("."))


def test_lint_original_cannot_claim_parody_fields() -> None:
    assert lint_card(_card(parody_of="Someone"), Path("."))


def test_lint_parody_rules() -> None:
    parody = _card(kind="parody_impression", enabled=False)
    assert any("parody_label" in p for p in lint_card(parody, Path(".")))
    parody["parody_of"] = "Someone"
    parody["parody_label"] = "Impression of Someone"
    assert any("parody_label" in p for p in lint_card(parody, Path(".")))
    parody["parody_label"] = "Parody / AI impression of Someone. Not affiliated with Someone."
    assert lint_card(parody, Path(".")) == []
    parody["enabled"] = True
    assert any("enabled: false" in p for p in lint_card(parody, Path(".")))


def test_prompt_file_cannot_escape_directory(tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    (tmp_path / "secret.md").write_text("x")
    problems = lint_card(
        _card(system_prompt=None, system_prompt_file="../secret.md"), tmp_path / "sub"
    )
    assert any("inside the personas directory" in p for p in problems)


def test_load_card_errors(tmp_path: Path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text("id: [unclosed")
    with pytest.raises(PersonaError, match="invalid YAML"):
        load_card(bad)
    bad.write_text(yaml.safe_dump(_card(id="X")))
    with pytest.raises(PersonaError):
        load_card(bad)


def test_duplicate_ids_rejected(tmp_path: Path) -> None:
    for name in ("a.yaml", "b.yaml"):
        (tmp_path / name).write_text(yaml.safe_dump(_card()))
    with pytest.raises(PersonaError, match="duplicate"):
        PersonaLibrary.load(tmp_path)
    assert "duplicate" in "; ".join(lint_directory(tmp_path)["b.yaml"])


def test_system_message_contains_guardrails_and_label() -> None:
    lib = PersonaLibrary.load(PERSONAS)
    p = lib.get("nature-narrator")
    assert p is not None
    msg = p.system_message()
    assert "Never write sexual content" in msg
    assert "never claim to be a real person" in msg
    assert "Never:" in msg
    campaigner = load_card(PERSONAS / "campaigner.yaml", PERSONAS)
    assert "parody / AI impression" in campaigner.system_message()


def test_scaffold_creates_disabled_valid_card(tmp_path: Path) -> None:
    path = scaffold_card(tmp_path, "new-voice", "New Voice")
    assert path.exists()
    assert (tmp_path / "prompts" / "new-voice.md").exists()
    assert lint_directory(tmp_path) == {}
    assert load_card(path, tmp_path).enabled is False
    with pytest.raises(PersonaError, match="already exists"):
        scaffold_card(tmp_path, "new-voice", "New Voice")
    with pytest.raises(PersonaError):
        scaffold_card(tmp_path, "Bad Id", "x")


def test_scaffold_parody_includes_label(tmp_path: Path) -> None:
    path = scaffold_card(tmp_path, "an-impression", "An Impression", parody_of="Jane Roe")
    card = load_card(path, tmp_path)
    assert card.is_parody and "Not affiliated" in (card.parody_label or "")
    assert lint_directory(tmp_path) == {}
