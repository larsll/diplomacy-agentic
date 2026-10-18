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


def _converse_request(monkeypatch: pytest.MonkeyPatch, model_id: str) -> dict:
    monkeypatch.setenv("DIPLOMACY_MODEL_ID", model_id)
    monkeypatch.setenv("DIPLOMACY_MODEL_API_FORMAT", "converse_stream")
    monkeypatch.setenv("AWS_REGION", "eu-central-1")
    loaded = model.load_model()
    tool_spec = {
        "name": "submit_orders",
        "description": "Submit orders.",
        "inputSchema": {"json": {"type": "object", "properties": {}}},
    }
    return loaded.format_request(
        [{"role": "user", "content": [{"text": "Your turn."}]}],
        tool_specs=[tool_spec],
        system_prompt_content=[{"text": "You are Austria."}],
    )


def test_bedrock_claude_models_inject_prompt_cache_points(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = _converse_request(monkeypatch, "eu.anthropic.claude-sonnet-5")

    assert {"cachePoint": {"type": "default"}} in request["system"]
    assert {"cachePoint": {"type": "default"}} in request["toolConfig"]["tools"]
    assert any("cachePoint" in block for block in request["messages"][-1]["content"])


def test_bedrock_non_claude_models_skip_prompt_cache_points(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = _converse_request(monkeypatch, "qwen.qwen3-32b")

    assert json.dumps(request).count("cachePoint") == 0
