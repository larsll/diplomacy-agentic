"""Model construction for a deployed Runtime resource."""

import json
import os
from typing import Any

from strands.models import BedrockModel, CacheConfig, OpenAIModel, OpenAIResponsesModel
from strands.types.content import SystemContentBlock


def _bedrock_cache_config(model_id: str) -> CacheConfig | None:
    # Strands only auto-caches Anthropic models and warns on every call for others.
    lowered = model_id.lower()
    if "claude" not in lowered and "anthropic" not in lowered:
        return None
    return CacheConfig(strategy="auto", tools_ttl=True)


def system_prompt_content(prompt: str) -> str | list[SystemContentBlock]:
    # Nova rejects cache points on tools and next to toolResult blocks, so Strands' automatic
    # message caching would break order retries; cache only the static system prompt instead.
    model_id = os.environ["DIPLOMACY_MODEL_ID"].lower()
    api_format = os.environ.get("DIPLOMACY_MODEL_API_FORMAT", "converse_stream")
    if api_format == "converse_stream" and "amazon.nova" in model_id:
        return [{"text": prompt}, {"cachePoint": {"type": "default"}}]
    return prompt


def load_model() -> Any:
    model_id = os.environ["DIPLOMACY_MODEL_ID"]
    region_name = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
    api_format = os.environ.get("DIPLOMACY_MODEL_API_FORMAT", "converse_stream")
    additional_params = json.loads(os.environ.get("DIPLOMACY_MODEL_ADDITIONAL_PARAMS", "{}"))

    if api_format == "responses":
        return OpenAIResponsesModel(
            model_id=model_id,
            params=additional_params,
            bedrock_mantle_config={"region": region_name},
        )
    if api_format == "chat_completions":
        return OpenAIModel(
            model_id=model_id,
            params=additional_params,
            bedrock_mantle_config={"region": region_name},
        )
    if api_format != "converse_stream":
        raise ValueError(f"unsupported DIPLOMACY_MODEL_API_FORMAT: {api_format}")
    max_tokens = os.environ.get("DIPLOMACY_MODEL_MAX_TOKENS")
    model_config: BedrockModel.BedrockConfig = {
        "model_id": model_id,
        "additional_request_fields": additional_params.get("additionalModelRequestFields"),
        "cache_config": _bedrock_cache_config(model_id),
    }
    if max_tokens is not None:
        if not max_tokens.isdecimal() or int(max_tokens) < 1:
            raise ValueError("DIPLOMACY_MODEL_MAX_TOKENS must be a positive integer")
        model_config["max_tokens"] = int(max_tokens)
    return BedrockModel(region_name=region_name, **model_config)
