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
        _validate_transport(entry, label, external=bool(providers[provider].get("external")))
        _validate_billing(entry, label)
        if provider == "huggingface":
            _validate_pinned_huggingface_model(model_id, label)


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
