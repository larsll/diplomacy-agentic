"""Model construction for a deployed Runtime resource."""

import json
import os
from typing import Any

from strands.models import BedrockModel, CacheConfig, OpenAIModel, OpenAIResponsesModel


def _bedrock_cache_config(model_id: str) -> CacheConfig | None:
    # Strands only auto-caches Anthropic models and warns on every call for others.
    lowered = model_id.lower()
    if "claude" not in lowered and "anthropic" not in lowered:
        return None
    return CacheConfig(strategy="auto", tools_ttl=True)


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
    return BedrockModel(
        model_id=model_id,
        region_name=region_name,
        additional_request_fields=additional_params.get("additionalModelRequestFields"),
        cache_config=_bedrock_cache_config(model_id),
    )
