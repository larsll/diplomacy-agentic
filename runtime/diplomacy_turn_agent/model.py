"""Model construction for a deployed Runtime resource, driven by the bundled model catalog.

Models are identified by the ``(provider, modelId)`` pair. A bare ``modelId`` (requests from
before provider identity existed) resolves only while exactly one catalog entry has that ID.
"""

import asyncio
import logging
import os
from collections.abc import AsyncIterator
from functools import cache
from typing import Any

import openai
from aws_bedrock_token_generator import provide_token
from credentials import ProviderAuthenticationError, credentials
from strands.models import BedrockModel, CacheConfig, OpenAIModel, OpenAIResponsesModel
from strands.types.content import SystemContentBlock

from config.catalog import (
    AmbiguousModelError,
    Catalog,
    UnknownModelError,
    effective_params,
    find_entry,
    is_external_provider,
    load_catalog,
    provider_registry,
    resolve_provider,
    validate_catalog,
)

# SDK debug logging can capture request headers; keep it off for the provider clients.
for _noisy_logger in ("openai", "httpx", "httpcore"):
    logging.getLogger(_noisy_logger).setLevel(logging.WARNING)


@cache
def _catalog() -> Catalog:
    return load_catalog()


def model_entry(model_id: str, provider: str | None = None) -> dict[str, Any]:
    catalog = _catalog()
    try:
        resolved = provider or resolve_provider(catalog, model_id)
        return dict(find_entry(catalog, resolved, model_id))
    except (UnknownModelError, AmbiguousModelError) as error:
        raise ValueError(str(error)) from error


def resolve_model_identity(model_id: str, provider: str | None = None) -> tuple[str, str]:
    """Return the full ``(provider, modelId)`` identity, rejecting unknown or ambiguous IDs."""
    entry = model_entry(model_id, provider)
    return entry["provider"], entry["modelId"]


def api_format(model_id: str, provider: str | None = None) -> str:
    return str(model_entry(model_id, provider).get("apiFormat", "converse_stream"))


def inject_rules(model_id: str, provider: str | None = None) -> bool:
    return bool(model_entry(model_id, provider).get("injectRules", True))


def _bedrock_cache_config(model_id: str) -> CacheConfig | None:
    # Strands only auto-caches Anthropic models and warns on every call for others.
    lowered = model_id.lower()
    if "claude" not in lowered and "anthropic" not in lowered:
        return None
    return CacheConfig(strategy="auto", tools_ttl=True)


def system_prompt_content(
    prompt: str, model_id: str, provider: str | None = None
) -> str | list[SystemContentBlock]:
    # Nova rejects cache points on tools and next to toolResult blocks, so Strands' automatic
    # message caching would break order retries; cache only the static system prompt instead.
    if api_format(model_id, provider) == "converse_stream" and "amazon.nova" in model_id.lower():
        return [{"text": prompt}, {"cachePoint": {"type": "default"}}]
    return prompt


def _region() -> str | None:
    return os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")


def _bedrock_runtime_openai_client_args(region: str | None) -> dict[str, Any]:
    if not region:
        raise ValueError("AWS_REGION is required for the bedrock-runtime OpenAI endpoint")

    async def bearer_token() -> str:
        # Minted per request: agents are cached per session and outlive a single token.
        return str(provide_token(region=region))

    return {
        "base_url": f"https://bedrock-runtime.{region}.amazonaws.com/openai/v1",
        "api_key": bearer_token,
    }


def _external_client_args(provider: str) -> dict[str, Any]:
    store = credentials()

    async def api_key() -> str:
        # Resolved per request so a rotated key reaches already-cached agents.
        return await asyncio.to_thread(store.api_key, provider)

    return {
        "base_url": provider_registry()[provider]["baseUrl"],
        "api_key": api_key,
        # Every failure stays visible; throttling is retried by Step Functions.
        "max_retries": 0,
    }


def _with_auth_retry(model: Any, provider: str) -> Any:
    """Refresh the credential once when the provider rejects it before any output is produced."""
    stream = model.stream
    store = credentials()

    async def authenticated_stream(*args: Any, **kwargs: Any) -> AsyncIterator[Any]:
        for attempt in (1, 2):
            started = False
            try:
                async for event in stream(*args, **kwargs):
                    started = True
                    yield event
                return
            except (openai.AuthenticationError, openai.PermissionDeniedError):
                store.invalidate(provider)
                if started or attempt == 2:
                    raise ProviderAuthenticationError(
                        f"Provider {provider} rejected the credential"
                    ) from None

    model.stream = authenticated_stream
    return model


def load_model(
    model_id: str,
    provider: str | None = None,
    reasoning_level: str | None = None,
    reasoning_params: dict[str, Any] | None = None,
) -> Any:
    entry = model_entry(model_id, provider)
    provider = entry["provider"]
    request_format = api_format(model_id, provider)
    additional_params = (
        reasoning_params
        if reasoning_params is not None
        else effective_params(entry, reasoning_level)
    )

    if request_format == "converse_stream":
        if provider != "bedrock-runtime":
            raise ValueError(f"converse_stream requires bedrock-runtime, not {provider!r}")
        model_config: BedrockModel.BedrockConfig = {
            "model_id": model_id,
            "additional_request_fields": additional_params.get("additionalModelRequestFields"),
            "cache_config": _bedrock_cache_config(model_id),
        }
        if "maxTokens" in entry:
            model_config["max_tokens"] = entry["maxTokens"]
        return BedrockModel(region_name=_region(), **model_config)

    model_class = {"responses": OpenAIResponsesModel, "chat_completions": OpenAIModel}.get(
        request_format
    )
    if model_class is None:
        raise ValueError(f"unsupported apiFormat: {request_format}")
    if provider == "bedrock-mantle":
        return model_class(
            model_id=model_id,
            params=additional_params,
            bedrock_mantle_config={"region": _region()},
        )
    if provider == "bedrock-runtime":
        return model_class(
            model_id=model_id,
            params=additional_params,
            client_args=_bedrock_runtime_openai_client_args(_region()),
        )
    if is_external_provider(provider):
        try:
            validate_catalog([entry])
        except Exception as error:
            raise ValueError(str(error)) from error
        loaded = model_class(
            model_id=model_id,
            params=additional_params,
            client_args=_external_client_args(provider),
        )
        return _with_auth_retry(loaded, provider)
    raise ValueError(f"unsupported model provider: {provider}")
