import json
from pathlib import Path
from typing import Any

import pytest

from config.catalog import provider_registry, validate_catalog

_CATALOG: list[dict[str, Any]] = json.loads(
    (Path(__file__).parents[1] / "model-catalog.json").read_text(encoding="utf-8")
)
_CROSS_REGION_PREFIXES = ("global.", "us.", "eu.", "apac.", "in.", "jp.", "au.", "ca.")
_OPENAI_COMPATIBLE_FORMATS = {"responses", "chat_completions"}


def _ids(entries: list[dict[str, Any]]) -> list[str]:
    return [entry["modelId"] for entry in entries]


def test_model_provider_pairs_are_unique() -> None:
    pairs = [(entry["provider"], entry["modelId"]) for entry in _CATALOG]
    assert len(set(pairs)) == len(pairs)


def test_bundled_catalog_is_valid() -> None:
    validate_catalog(_CATALOG)


def test_mistral_large_4_uses_ollama_responses_and_published_prices() -> None:
    entries = [
        entry
        for entry in _CATALOG
        if (entry["provider"], entry["modelId"]) == ("ollama-cloud", "mistral-large-4")
    ]
    assert len(entries) == 1
    entry = entries[0]
    assert entry["displayName"] == "Mistral Large 4"
    assert entry["apiFormat"] == "responses"
    assert entry["inputPricePer1k"] == 0.0007
    assert entry["outputPricePer1k"] == 0.0021
    assert entry["cacheReadPricePer1k"] == 0.00007
    assert entry["cacheWritePricePer1k"] == entry["inputPricePer1k"]


@pytest.mark.parametrize("entry", _CATALOG, ids=_ids(_CATALOG))
def test_entry_declares_a_supported_endpoint_and_api_format(entry: dict[str, Any]) -> None:
    assert entry["provider"] in provider_registry()
    assert entry.get("apiFormat", "converse_stream") in {
        "converse_stream",
        *_OPENAI_COMPATIBLE_FORMATS,
    }


@pytest.mark.parametrize("entry", _CATALOG, ids=_ids(_CATALOG))
def test_converse_models_are_served_by_bedrock_runtime(entry: dict[str, Any]) -> None:
    if entry.get("apiFormat", "converse_stream") == "converse_stream":
        assert entry["provider"] == "bedrock-runtime"


@pytest.mark.parametrize("entry", _CATALOG, ids=_ids(_CATALOG))
def test_mantle_models_use_in_region_ids(entry: dict[str, Any]) -> None:
    # Mantle has no cross-region inference profiles; it returns 404 for e.g. global.* IDs.
    if entry["provider"] == "bedrock-mantle":
        assert not entry["modelId"].startswith(_CROSS_REGION_PREFIXES)
        assert entry.get("apiFormat") in _OPENAI_COMPATIBLE_FORMATS


@pytest.mark.parametrize("entry", _CATALOG, ids=_ids(_CATALOG))
def test_max_tokens_is_a_positive_integer_when_set(entry: dict[str, Any]) -> None:
    if "maxTokens" in entry:
        assert isinstance(entry["maxTokens"], int) and entry["maxTokens"] > 0
