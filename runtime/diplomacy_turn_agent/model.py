"""Model construction for a deployed Runtime resource."""

import json
import os
from typing import Any

from strands.models import BedrockModel, OpenAIModel, OpenAIResponsesModel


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
    )
