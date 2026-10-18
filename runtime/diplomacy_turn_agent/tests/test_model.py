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


def test_catalogued_max_tokens_reaches_converse_request(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DIPLOMACY_MODEL_MAX_TOKENS", "8192")

    request = _converse_request(monkeypatch, "eu.anthropic.claude-sonnet-5")

    assert request["inferenceConfig"]["maxTokens"] == 8192


@pytest.mark.parametrize("value", ["0", "-1", "1.5", "invalid", ""])
def test_invalid_max_tokens_is_explicit_error(
    monkeypatch: pytest.MonkeyPatch,
    value: str,
) -> None:
    monkeypatch.setenv("DIPLOMACY_MODEL_MAX_TOKENS", value)

    with pytest.raises(ValueError, match="must be a positive integer"):
        _converse_request(monkeypatch, "eu.anthropic.claude-sonnet-5")


def test_unconfigured_max_tokens_preserves_sdk_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DIPLOMACY_MODEL_MAX_TOKENS", raising=False)

    request = _converse_request(monkeypatch, "eu.amazon.nova-pro-v1:0")

    assert "maxTokens" not in request["inferenceConfig"]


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


def test_bedrock_nova_caches_only_the_system_prompt(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DIPLOMACY_MODEL_ID", "eu.amazon.nova-pro-v1:0")
    monkeypatch.setenv("DIPLOMACY_MODEL_API_FORMAT", "converse_stream")
    monkeypatch.setenv("AWS_REGION", "eu-central-1")
    loaded = model.load_model()
    tool_result_turn = [
        {"role": "user", "content": [{"text": "Submit orders."}]},
        {
            "role": "assistant",
            "content": [{"toolUse": {"toolUseId": "t1", "name": "submit_orders", "input": {}}}],
        },
        {
            "role": "user",
            "content": [
                {"toolResult": {"toolUseId": "t1", "status": "error", "content": [{"text": "x"}]}}
            ],
        },
    ]

    request = loaded.format_request(
        tool_result_turn,
        tool_specs=[
            {
                "name": "submit_orders",
                "description": "Submit orders.",
                "inputSchema": {"json": {"type": "object", "properties": {}}},
            }
        ],
        system_prompt_content=model.system_prompt_content("You are Germany."),
    )

    assert request["system"] == [
        {"text": "You are Germany."},
        {"cachePoint": {"type": "default"}},
    ]
    assert "cachePoint" not in json.dumps(request["toolConfig"])
    assert "cachePoint" not in json.dumps(request["messages"])


@pytest.mark.parametrize(
    ("model_id", "api_format"),
    [
        ("eu.anthropic.claude-sonnet-5", "converse_stream"),
        ("qwen.qwen3-32b", "converse_stream"),
        ("amazon.nova-pro-v1:0", "chat_completions"),
    ],
)
def test_system_prompt_content_is_plain_text_outside_nova_converse(
    monkeypatch: pytest.MonkeyPatch, model_id: str, api_format: str
) -> None:
    monkeypatch.setenv("DIPLOMACY_MODEL_ID", model_id)
    monkeypatch.setenv("DIPLOMACY_MODEL_API_FORMAT", api_format)

    assert model.system_prompt_content("prompt") == "prompt"
