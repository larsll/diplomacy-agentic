from typing import Any

import pytest

from config import game_config
from config.catalog import (
    AmbiguousModelError,
    InvalidCatalogError,
    UnknownModelError,
    effective_params,
    enabled_external_providers,
    find_entry,
    is_external_provider,
    is_subscription_billed,
    load_catalog,
    provider_registry,
    provider_statuses,
    resolve_provider,
    validate_catalog,
)


def _entry(
    provider: str = "ollama-cloud", model_id: str = "gpt-oss:120b", **extra: Any
) -> dict[str, Any]:
    return {
        "provider": provider,
        "modelId": model_id,
        "apiFormat": "responses",
        "inputPricePer1k": 0.001,
        "outputPricePer1k": 0.002,
        **extra,
    }


def test_registry_declares_external_providers_with_endpoints() -> None:
    assert is_external_provider("ollama-cloud") and is_external_provider("huggingface")
    assert not is_external_provider("bedrock-runtime")
    for provider in ("ollama-cloud", "huggingface"):
        assert provider_registry()[provider]["baseUrl"].startswith("https://")


def test_same_model_id_may_repeat_across_providers_but_not_within_one() -> None:
    validate_catalog(
        [_entry("ollama-cloud", "shared"), _entry("bedrock-mantle", "shared")],
    )

    with pytest.raises(InvalidCatalogError, match="duplicate"):
        validate_catalog([_entry("ollama-cloud", "shared"), _entry("ollama-cloud", "shared")])


def test_lookup_requires_the_pair_and_legacy_ids_must_be_unambiguous() -> None:
    catalog = [
        _entry("ollama-cloud", "shared"),
        _entry("bedrock-mantle", "shared"),
        _entry(model_id="solo"),
    ]

    assert find_entry(catalog, "bedrock-mantle", "shared")["provider"] == "bedrock-mantle"
    assert resolve_provider(catalog, "solo") == "ollama-cloud"
    with pytest.raises(AmbiguousModelError):
        resolve_provider(catalog, "shared")
    with pytest.raises(UnknownModelError):
        resolve_provider(catalog, "missing")
    with pytest.raises(UnknownModelError):
        find_entry(catalog, "huggingface", "shared")


def test_deprecated_entry_remains_resolvable() -> None:
    entry = _entry(deprecated=True)
    validate_catalog([entry])
    assert find_entry([entry], entry["provider"], entry["modelId"]) == entry
    assert resolve_provider([entry], entry["modelId"]) == entry["provider"]


def test_reasoning_presets_deep_merge_and_remove_inherited_fields() -> None:
    entry = next(
        entry for entry in load_catalog() if entry["modelId"] == "global.anthropic.claude-sonnet-5"
    )
    default = effective_params(entry, "adaptive-medium")
    disabled = effective_params(entry, "off")
    high = effective_params(entry, "adaptive-high")
    assert default == entry["additionalParams"]
    assert disabled["additionalModelRequestFields"] == {"thinking": {"type": "disabled"}}
    assert high["additionalModelRequestFields"] == {
        "thinking": {"type": "adaptive"},
        "output_config": {"effort": "high"},
    }
    high["additionalModelRequestFields"]["thinking"]["type"] = "disabled"
    assert entry["additionalParams"]["additionalModelRequestFields"]["thinking"] == {
        "type": "adaptive"
    }
    entry["additionalParams"] = {}
    assert effective_params(entry, "off") == {
        "additionalModelRequestFields": {"thinking": {"type": "disabled"}}
    }


def test_claude_5_presets_do_not_offer_unsupported_manual_thinking() -> None:
    entries = [
        entry
        for entry in load_catalog()
        if entry["modelId"].startswith(
            (
                "global.anthropic.claude-sonnet-5",
                "global.anthropic.claude-opus-5",
                "global.anthropic.claude-haiku-5",
            )
        )
    ]
    assert entries
    for entry in entries:
        for level in entry["reasoning"]["levels"]:
            params = effective_params(entry, level["id"])
            assert params["additionalModelRequestFields"]["thinking"]["type"] != "enabled"


@pytest.mark.parametrize("bad", ["duplicate", "default", "patch", "budget", "nonobject"])
def test_reasoning_catalog_rejects_invalid_presets(bad: str) -> None:
    entry = next(
        entry for entry in load_catalog() if entry["modelId"] == "global.anthropic.claude-sonnet-5"
    )
    levels = entry["reasoning"]["levels"]
    if bad == "duplicate":
        levels[1]["id"] = levels[0]["id"]
    elif bad == "default":
        entry["reasoning"]["default"] = "missing"
    elif bad == "patch":
        levels[0]["additionalParams"] = {"reasoning": {"effort": "high"}}
    elif bad == "budget":
        levels[-1]["additionalParams"]["additionalModelRequestFields"]["thinking"][
            "budget_tokens"
        ] = entry["maxTokens"]
    else:
        levels[0]["additionalParams"] = []
    with pytest.raises(InvalidCatalogError):
        validate_catalog([entry])


def test_openai_reasoning_patches_cannot_use_converse_fields() -> None:
    entry = next(entry for entry in load_catalog() if entry["modelId"] == "global.openai.gpt-6-sol")
    entry["reasoning"]["levels"][0]["additionalParams"] = {"additionalModelRequestFields": {}}
    with pytest.raises(InvalidCatalogError, match="top-level params"):
        validate_catalog([entry])


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        (_entry("unknown-provider"), "unknown provider"),
        (_entry(apiFormat="converse_stream"), "requires bedrock-runtime"),
        ({k: v for k, v in _entry().items() if k != "apiFormat"}, "requires bedrock-runtime"),
        (_entry(apiFormat="chat_completions"), "responsesIncompatibility"),
        (
            _entry(apiFormat="chat_completions", responsesIncompatibility="no tool streaming"),
            "conformanceEvidence",
        ),
        ({k: v for k, v in _entry().items() if k != "inputPricePer1k"}, "inputPricePer1k"),
        (_entry(billing="subscription"), "must not declare token prices"),
        (_entry(billing="free"), "unsupported billing"),
        (_entry(deprecated="true"), "deprecated must be a boolean"),
    ],
)
def test_invalid_external_entries_are_rejected(entry: dict[str, Any], message: str) -> None:
    with pytest.raises(InvalidCatalogError, match=message):
        validate_catalog([entry])


def test_documented_chat_completions_exception_is_accepted() -> None:
    validate_catalog(
        [
            _entry(
                apiFormat="chat_completions",
                responsesIncompatibility="Responses drops tool results",
                conformanceEvidence="check_model_catalog run 2026-01-01",
            )
        ]
    )


def test_subscription_models_declare_no_prices() -> None:
    subscription = {
        "provider": "ollama-cloud",
        "modelId": "pro-model",
        "apiFormat": "responses",
        "billing": "subscription",
    }

    validate_catalog([subscription])

    assert is_subscription_billed(subscription)
    assert not is_subscription_billed(_entry())
    assert not is_subscription_billed(None)


@pytest.mark.parametrize("backend", ["fastest", "cheapest", "preferred", "auto"])
def test_huggingface_policy_routing_is_rejected(backend: str) -> None:
    with pytest.raises(InvalidCatalogError, match="Hugging Face"):
        validate_catalog([_entry("huggingface", f"org/model:{backend}")])


@pytest.mark.parametrize("model_id", ["org/model", "model:together", "org/model:"])
def test_huggingface_models_must_be_pinned_to_a_backend(model_id: str) -> None:
    with pytest.raises(InvalidCatalogError, match="pinned"):
        validate_catalog([_entry("huggingface", model_id)])


def test_pinned_huggingface_model_is_accepted() -> None:
    validate_catalog([_entry("huggingface", "openai/gpt-oss-120b:together")])


def test_enabled_providers_come_from_names_and_ignore_bedrock_and_unknown_values() -> None:
    environ = {"ENABLED_EXTERNAL_PROVIDERS": "ollama-cloud, bedrock-runtime,nope,"}

    assert enabled_external_providers(environ) == frozenset({"ollama-cloud"})
    assert enabled_external_providers({}) == frozenset()


def test_provider_status_exposes_no_endpoints_or_secrets() -> None:
    statuses = provider_statuses({"ollama-cloud"})

    by_name = {status["provider"]: status for status in statuses}
    assert by_name["ollama-cloud"]["enabled"] is True
    assert by_name["huggingface"]["enabled"] is False
    assert by_name["bedrock-runtime"]["enabled"] is True
    assert "baseUrl" not in str(statuses) and "secret" not in str(statuses).lower()


def test_disabled_external_providers_are_rejected_before_a_game_can_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    catalog = [*load_catalog(), _entry("ollama-cloud", "gpt-oss:120b")]
    monkeypatch.setattr(game_config, "load_catalog", lambda: catalog)
    override = {"powers": {"ENGLAND": {"provider": "ollama-cloud", "modelId": "gpt-oss:120b"}}}

    with pytest.raises(game_config.InvalidGameConfigError, match="not enabled"):
        game_config.merge_game_config(override, enabled_providers=frozenset())

    config = game_config.merge_game_config(override, enabled_providers={"ollama-cloud"})
    assert config["powers"]["ENGLAND"]["provider"] == "ollama-cloud"
