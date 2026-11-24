import main
import pytest


@pytest.fixture(autouse=True)
def power_role(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DIPLOMACY_ROLE", "FRANCE")


def test_system_prompt_includes_rules_primer_by_default() -> None:
    prompt = main._system_prompt()

    rules = main._PROMPTS.joinpath("rules_layer.md").read_text(encoding="utf-8").strip()
    persona = main._PROMPTS.joinpath("persona_template.md").read_text(encoding="utf-8").strip()

    assert prompt.startswith(rules)
    assert persona.replace("{power}", "FRANCE") in prompt
    assert "Map adjacency:" in prompt


def test_rules_primer_requires_supporter_adjacent_to_destination() -> None:
    prompt = " ".join(main._system_prompt().split())

    assert "could itself move into the **destination** of the supported move" in prompt
    assert "is valid only if `<FROM>` is adjacent to `<TO2>`" in prompt
    assert "Silesia is not adjacent to Vienna" in prompt
    assert "adjacent to the target's origin" not in prompt
    assert "adjacent to `<FROM2>`" not in prompt


def test_system_prompt_omits_rules_primer_on_opt_out() -> None:
    prompt = main._system_prompt(inject_rules=False)

    rules = main._PROMPTS.joinpath("rules_layer.md").read_text(encoding="utf-8").strip()
    persona = main._PROMPTS.joinpath("persona_template.md").read_text(encoding="utf-8").strip()

    assert rules not in prompt
    assert prompt.startswith(persona.replace("{power}", "FRANCE"))
    assert "Map adjacency:" in prompt


def test_narrator_prompt_is_unaffected_by_opt_out(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DIPLOMACY_ROLE", "NARRATOR")

    prompt = main._system_prompt(inject_rules=False)

    assert (
        prompt == main._PROMPTS.joinpath("narrator_prompt.md").read_text(encoding="utf-8").strip()
    )


def test_rules_primer_requires_support_to_reach_the_destination() -> None:
    prompt = main._system_prompt()

    assert "`<FROM>` is adjacent\n  to `<TO2>`" in prompt
    assert "does *not* need to be adjacent to the supported unit's origin" in prompt
    assert "Invalid: a unit in Silesia supports Bohemia -> Vienna" in prompt
    assert "adjacent to `<FROM2>`" not in prompt
