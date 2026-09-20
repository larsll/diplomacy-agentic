"""Model construction for a deployed Runtime resource."""

import os

from strands.models import BedrockModel


def load_model() -> BedrockModel:
    model_id = os.environ["DIPLOMACY_MODEL_ID"]
    region_name = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
    return BedrockModel(model_id=model_id, region_name=region_name)
