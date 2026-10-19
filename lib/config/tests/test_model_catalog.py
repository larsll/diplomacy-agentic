import json
from pathlib import Path
from typing import Any

import pytest

_CATALOG: list[dict[str, Any]] = json.loads(
    (Path(__file__).parents[1] / "model-catalog.json").read_text(encoding="utf-8")
)
_CROSS_REGION_PREFIXES = ("global.", "us.", "eu.", "apac.", "in.", "jp.", "au.", "ca.")
_OPENAI_COMPATIBLE_FORMATS = {"responses", "chat_completions"}


def _ids(entries: list[dict[str, Any]]) -> list[str]:
    return [entry["modelId"] for entry in entries]


def test_model_ids_are_unique() -> None:
    assert len(set(_ids(_CATALOG))) == len(_CATALOG)


@pytest.mark.parametrize("entry", _CATALOG, ids=_ids(_CATALOG))
def test_entry_declares_a_supported_endpoint_and_api_format(entry: dict[str, Any]) -> None:
    assert entry["provider"] in {"bedrock-runtime", "bedrock-mantle"}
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
