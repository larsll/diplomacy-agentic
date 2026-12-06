"""Provider registry and curated model catalog: identity, validation, and legacy resolution.

A model is identified by the ``(provider, modelId)`` pair; ``modelId`` alone may repeat across
providers. Only a pair is ever used for lookup except for explicitly legacy records that carry a
bare ``modelId``, which resolve only while exactly one catalog entry has that ID.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Collection, Iterable, Mapping
from copy import deepcopy
from functools import cache
from pathlib import Path
from typing import Any, cast

_CONFIG_DIR = Path(__file__).parent
ENABLED_EXTERNAL_PROVIDERS_ENV = "ENABLED_EXTERNAL_PROVIDERS"
API_FORMATS = frozenset({"converse_stream", "responses", "chat_completions"})
BILLING_MODES = frozenset({"metered", "subscription"})
# `model:backend` selectors that let the router change backend between calls.
_UNPINNED_HF_BACKENDS = frozenset({"fastest", "cheapest", "preferred", "auto"})
_HF_PINNED_MODEL_ID = re.compile(r"^[^\s:]+/[^\s:]+:[A-Za-z0-9][A-Za-z0-9_.-]*$")

Catalog = list[dict[str, Any]]
ModelKey = tuple[str, str]


class InvalidCatalogError(ValueError):
    """Raised when the model catalog or provider registry violates a catalog invariant."""


class UnknownModelError(LookupError):
    """Raised when no catalog entry matches the requested model identity."""


class AmbiguousModelError(LookupError):
    """Raised when a bare ``modelId`` matches catalog entries from several providers."""


@cache
def provider_registry() -> Mapping[str, Mapping[str, Any]]:
    registry = json.loads((_CONFIG_DIR / "providers.json").read_text(encoding="utf-8"))
    return cast(Mapping[str, Mapping[str, Any]], registry)


def is_external_provider(provider: str) -> bool:
    return bool(provider_registry().get(provider, {}).get("external", False))


def load_catalog(path: Path | None = None) -> Catalog:
    catalog = json.loads((path or _CONFIG_DIR / "model-catalog.json").read_text(encoding="utf-8"))
    return cast(Catalog, catalog)


def enabled_external_providers(environ: Mapping[str, str] | None = None) -> frozenset[str]:
    """Names of external providers the operator opted in to, from deployment configuration."""
    raw = (environ if environ is not None else os.environ).get(ENABLED_EXTERNAL_PROVIDERS_ENV, "")
    return frozenset(
        name for part in raw.split(",") if (name := part.strip()) and is_external_provider(name)
    )


def provider_statuses(enabled_external: Collection[str]) -> list[dict[str, Any]]:
    """Non-sensitive provider status for the SPA: no endpoints, secret references, or keys."""
    return [
        {
            "provider": name,
            "label": details["label"],
            "external": bool(details.get("external", False)),
            "enabled": not details.get("external", False) or name in enabled_external,
        }
        for name, details in provider_registry().items()
    ]


def entry_key(entry: Mapping[str, Any]) -> ModelKey:
    return (entry["provider"], entry["modelId"])


def find_entry(
    catalog: Iterable[Mapping[str, Any]], provider: str, model_id: str
) -> Mapping[str, Any]:
    for entry in catalog:
        if entry_key(entry) == (provider, model_id):
            return entry
    raise UnknownModelError(f"model {provider}/{model_id} is not in the model catalog")


def resolve_provider(catalog: Iterable[Mapping[str, Any]], model_id: str) -> str:
    """Resolve a legacy bare ``modelId`` to its provider, rejecting unknown or ambiguous IDs."""
    providers: list[str] = sorted(
        {str(entry["provider"]) for entry in catalog if entry["modelId"] == model_id}
    )
    if not providers:
        raise UnknownModelError(f"model {model_id!r} is not in the model catalog")
    if len(providers) > 1:
        raise AmbiguousModelError(
            f"model {model_id!r} is offered by several providers ({', '.join(providers)}); "
            "a provider is required"
        )
    return providers[0]


def _merge_params(base: Mapping[str, Any], patch: Mapping[str, Any]) -> dict[str, Any]:
    merged = deepcopy(dict(base))
    for key, value in patch.items():
        if value is None:
            merged.pop(key, None)
        elif isinstance(value, Mapping):
            current = merged.get(key)
            merged[key] = _merge_params(current if isinstance(current, Mapping) else {}, value)
        else:
            merged[key] = deepcopy(value)
    return merged


def effective_params(entry: Mapping[str, Any], level_id: str | None = None) -> dict[str, Any]:
    """Resolve a preset over static parameters. Null patch values remove inherited keys."""
    base = entry.get("additionalParams", {})
    if not isinstance(base, Mapping):
        raise InvalidCatalogError("additionalParams must be an object")
    if level_id is None:
        return deepcopy(dict(base))
    reasoning = entry.get("reasoning")
    if not isinstance(reasoning, Mapping):
        raise InvalidCatalogError("model does not support reasoning levels")
    level = next((level for level in reasoning["levels"] if level["id"] == level_id), None)
    if level is None:
        raise InvalidCatalogError(f"unknown reasoning level: {level_id}")
    return _merge_params(base, level["additionalParams"])


def validate_catalog(
    catalog: Iterable[Mapping[str, Any]],
    registry: Mapping[str, Mapping[str, Any]] | None = None,
) -> None:
    """Reject catalogs that break identity, routing, pricing, or transport invariants."""
    providers = registry if registry is not None else provider_registry()
    seen: set[ModelKey] = set()
    for entry in catalog:
        provider = entry.get("provider")
        model_id = entry.get("modelId")
        label = f"{provider}/{model_id}"
        if not isinstance(provider, str) or provider not in providers:
            raise InvalidCatalogError(f"{label}: unknown provider")
        if not isinstance(model_id, str) or not model_id:
            raise InvalidCatalogError(f"{label}: modelId must be a non-empty string")
        if (provider, model_id) in seen:
            raise InvalidCatalogError(f"{label}: duplicate provider/modelId pair")
        seen.add((provider, model_id))
        if "deprecated" in entry and not isinstance(entry["deprecated"], bool):
            raise InvalidCatalogError(f"{label}: deprecated must be a boolean")
        _validate_transport(entry, label, external=bool(providers[provider].get("external")))
        _validate_billing(entry, label)
        _validate_reasoning(entry, label)
        if provider == "huggingface":
            _validate_pinned_huggingface_model(model_id, label)


def _validate_reasoning(entry: Mapping[str, Any], label: str) -> None:
    if "additionalParams" in entry and not isinstance(entry["additionalParams"], dict):
        raise InvalidCatalogError(f"{label}: additionalParams must be an object")
    if "reasoning" not in entry:
        return
    reasoning = entry["reasoning"]
    if (
        not isinstance(reasoning, dict)
        or not isinstance(reasoning.get("label"), str)
        or not reasoning["label"].strip()
    ):
        raise InvalidCatalogError(f"{label}: reasoning requires a label")
    levels = reasoning.get("levels")
    if not isinstance(levels, list) or not levels:
        raise InvalidCatalogError(f"{label}: reasoning levels must be a non-empty list")
    seen: set[str] = set()
    for level in levels:
        if not isinstance(level, dict):
            raise InvalidCatalogError(f"{label}: reasoning level must be an object")
        level_id, name, patch = level.get("id"), level.get("label"), level.get("additionalParams")
        if not isinstance(level_id, str) or not level_id.strip() or level_id in seen:
            raise InvalidCatalogError(f"{label}: reasoning level ids must be non-empty and unique")
        seen.add(level_id)
        if not isinstance(name, str) or not name.strip() or not isinstance(patch, dict):
            raise InvalidCatalogError(f"{label}: reasoning level requires a label and object patch")
        if entry.get("apiFormat", "converse_stream") == "converse_stream" and (
            set(patch) - {"additionalModelRequestFields"}
            or not isinstance(patch.get("additionalModelRequestFields", {}), dict)
        ):
            raise InvalidCatalogError(
                f"{label}: converse reasoning patches require additionalModelRequestFields"
            )
        if (
            entry.get("apiFormat", "converse_stream") != "converse_stream"
            and "additionalModelRequestFields" in patch
        ):
            raise InvalidCatalogError(f"{label}: OpenAI reasoning patches require top-level params")
        params = _merge_params(entry.get("additionalParams", {}), patch)
        fields = params.get("additionalModelRequestFields", {})
        thinking = fields.get("thinking", {}) if isinstance(fields, dict) else {}
        budget = thinking.get("budget_tokens") if isinstance(thinking, dict) else None
        if budget is not None and (
            isinstance(budget, bool)
            or not isinstance(budget, int)
            or budget < 1
            or not isinstance(entry.get("maxTokens"), int)
            or budget >= entry["maxTokens"]
        ):
            raise InvalidCatalogError(
                f"{label}: budget_tokens must be positive and below maxTokens"
            )
    if not isinstance(reasoning.get("default"), str) or reasoning["default"] not in seen:
        raise InvalidCatalogError(f"{label}: reasoning default must name a level")
    if effective_params(entry, reasoning["default"]) != entry.get("additionalParams", {}):
        raise InvalidCatalogError(f"{label}: reasoning default must preserve additionalParams")


def _validate_transport(entry: Mapping[str, Any], label: str, *, external: bool) -> None:
    api_format = entry.get("apiFormat", "converse_stream")
    if api_format not in API_FORMATS:
        raise InvalidCatalogError(f"{label}: unsupported apiFormat {api_format!r}")
    if api_format == "converse_stream" and entry["provider"] != "bedrock-runtime":
        raise InvalidCatalogError(f"{label}: converse_stream requires bedrock-runtime")
    if not external:
        return
    if "apiFormat" not in entry or api_format == "converse_stream":
        raise InvalidCatalogError(f"{label}: external providers must declare an OpenAI apiFormat")
    if api_format == "chat_completions":
        # Responses is the preferred transport; a Chat Completions entry is an explicit exception.
        missing = [
            field
            for field in ("responsesIncompatibility", "conformanceEvidence")
            if not isinstance(entry.get(field), str) or not entry[field].strip()
        ]
        if missing:
            raise InvalidCatalogError(
                f"{label}: chat_completions requires {' and '.join(missing)} documenting why "
                "Responses cannot be used"
            )


def _validate_billing(entry: Mapping[str, Any], label: str) -> None:
    billing = entry.get("billing", "metered")
    if billing not in BILLING_MODES:
        raise InvalidCatalogError(f"{label}: unsupported billing mode {billing!r}")
    price_fields = ("inputPricePer1k", "outputPricePer1k")
    if billing == "metered":
        for field in price_fields:
            value = entry.get(field)
            if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
                raise InvalidCatalogError(f"{label}: metered billing requires {field}")
    elif any(
        field in entry for field in (*price_fields, "cacheReadPricePer1k", "cacheWritePricePer1k")
    ):
        # A subscription has no per-token USD price; inventing one would hide unknown cost.
        raise InvalidCatalogError(f"{label}: subscription billing must not declare token prices")


def _validate_pinned_huggingface_model(model_id: str, label: str) -> None:
    if not _HF_PINNED_MODEL_ID.match(model_id):
        raise InvalidCatalogError(
            f"{label}: Hugging Face models must be pinned as org/model:backend"
        )
    if model_id.rsplit(":", 1)[1].lower() in _UNPINNED_HF_BACKENDS:
        raise InvalidCatalogError(f"{label}: Hugging Face auto/policy routing is not allowed")


def is_subscription_billed(entry: Mapping[str, Any] | None) -> bool:
    return entry is not None and entry.get("billing", "metered") == "subscription"
