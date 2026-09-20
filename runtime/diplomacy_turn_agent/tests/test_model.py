import json

import model
import pytest


@pytest.mark.parametrize(
    ("api_format", "model_type"),
    [
        ("converse_stream", "BedrockModel"),
        ("chat_completions", "OpenAIModel"),
        ("responses", "OpenAIResponsesModel"),
    ],
)
def test_load_model_selects_the_catalogued_api_adapter(
    monkeypatch: pytest.MonkeyPatch,
    api_format: str,
    model_type: str,
) -> None:
    monkeypatch.setenv("DIPLOMACY_MODEL_ID", "example.model")
    monkeypatch.setenv("DIPLOMACY_MODEL_API_FORMAT", api_format)
    monkeypatch.setenv("DIPLOMACY_MODEL_ADDITIONAL_PARAMS", json.dumps({"key": "value"}))
    monkeypatch.setenv("AWS_REGION", "eu-central-1")

    loaded = model.load_model()

    assert type(loaded).__name__ == model_type


def test_load_model_rejects_unknown_api_format(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DIPLOMACY_MODEL_ID", "example.model")
    monkeypatch.setenv("DIPLOMACY_MODEL_API_FORMAT", "unknown")

    with pytest.raises(ValueError, match="unsupported DIPLOMACY_MODEL_API_FORMAT"):
        model.load_model()