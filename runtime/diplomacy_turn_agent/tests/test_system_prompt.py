import main
import pytest


@pytest.fixture(autouse=True)
def power_role(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DIPLOMACY_ROLE", "FRANCE")
    monkeypatch.delenv("DIPLOMACY_INJECT_RULES", raising=False)


def test_system_prompt_includes_rules_primer_by_default() -> None:
    prompt = main._system_prompt()

    rules = main._PROMPTS.joinpath("rules_layer.md").read_text(encoding="utf-8").strip()
    persona = main._PROMPTS.joinpath("persona_template.md").read_text(encoding="utf-8").strip()

    assert prompt.startswith(rules)
    assert persona.replace("{power}", "FRANCE") in prompt
    assert "Map adjacency:" in prompt


def test_system_prompt_omits_rules_primer_on_opt_out(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DIPLOMACY_INJECT_RULES", "false")

    prompt = main._system_prompt()

    rules = main._PROMPTS.joinpath("rules_layer.md").read_text(encoding="utf-8").strip()
    persona = main._PROMPTS.joinpath("persona_template.md").read_text(encoding="utf-8").strip()

    assert rules not in prompt
    assert prompt.startswith(persona.replace("{power}", "FRANCE"))
    assert "Map adjacency:" in prompt


def test_narrator_prompt_is_unaffected_by_opt_out(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DIPLOMACY_ROLE", "NARRATOR")
    monkeypatch.setenv("DIPLOMACY_INJECT_RULES", "false")

    prompt = main._system_prompt()

    assert (
        prompt
        == main._PROMPTS.joinpath("narrator_prompt.md").read_text(encoding="utf-8").strip()
    )
