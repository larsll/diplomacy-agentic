"""Model construction for a deployed Runtime resource, driven by the bundled model catalog."""

import json
import os
from functools import cache
from pathlib import Path
from typing import Any

from aws_bedrock_token_generator import provide_token
from strands.models import BedrockModel, CacheConfig, OpenAIModel, OpenAIResponsesModel
from strands.types.content import SystemContentBlock

_BUNDLED_CATALOG = Path(__file__).parent / "model-catalog.json"
_CATALOG = (
    _BUNDLED_CATALOG
    if _BUNDLED_CATALOG.exists()
    else Path(__file__).parents[2] / "lib" / "config" / "model-catalog.json"
)


@cache
def _catalog() -> dict[str, dict[str, Any]]:
    entries = json.loads(_CATALOG.read_text(encoding="utf-8"))
    return {entry["modelId"]: entry for entry in entries}


def model_entry(model_id: str) -> dict[str, Any]:
    entry = _catalog().get(model_id)
    if entry is None:
        raise ValueError(f"model {model_id!r} is not in the model catalog")
    return entry


def api_format(model_id: str) -> str:
    return str(model_entry(model_id).get("apiFormat", "converse_stream"))


def inject_rules(model_id: str) -> bool:
    return bool(model_entry(model_id).get("injectRules", True))


def _bedrock_cache_config(model_id: str) -> CacheConfig | None:
    # Strands only auto-caches Anthropic models and warns on every call for others.
    lowered = model_id.lower()
    if "claude" not in lowered and "anthropic" not in lowered:
        return None
    return CacheConfig(strategy="auto", tools_ttl=True)


def system_prompt_content(prompt: str, model_id: str) -> str | list[SystemContentBlock]:
    # Nova rejects cache points on tools and next to toolResult blocks, so Strands' automatic
    # message caching would break order retries; cache only the static system prompt instead.
    if api_format(model_id) == "converse_stream" and "amazon.nova" in model_id.lower():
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


def load_model(model_id: str) -> Any:
    entry = model_entry(model_id)
    provider = entry["provider"]
    request_format = api_format(model_id)
    additional_params = entry.get("additionalParams", {})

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
    raise ValueError(f"unsupported model provider: {provider}")
