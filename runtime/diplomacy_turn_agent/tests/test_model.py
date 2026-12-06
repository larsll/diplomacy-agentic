import asyncio
import json
from typing import Any, cast

import model
import pytest
from strands.models import OpenAIResponsesModel


@pytest.fixture(autouse=True)
def region(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AWS_REGION", "eu-central-1")


def _with_catalog(monkeypatch: pytest.MonkeyPatch, *entries: dict[str, Any]) -> None:
    monkeypatch.setattr(model, "_catalog", lambda: list(entries))


@pytest.mark.parametrize(
    ("provider", "api_format", "model_type"),
    [
        ("bedrock-runtime", "converse_stream", "BedrockModel"),
        ("bedrock-mantle", "chat_completions", "OpenAIModel"),
        ("bedrock-mantle", "responses", "OpenAIResponsesModel"),
        ("bedrock-runtime", "chat_completions", "OpenAIModel"),
        ("bedrock-runtime", "responses", "OpenAIResponsesModel"),
    ],
)
def test_load_model_selects_the_catalogued_api_adapter(
    monkeypatch: pytest.MonkeyPatch,
    provider: str,
    api_format: str,
    model_type: str,
) -> None:
    _with_catalog(
        monkeypatch,
        {
            "provider": provider,
            "modelId": "example.model",
            "apiFormat": api_format,
            "additionalParams": {"key": "value"},
        },
    )

    loaded = model.load_model("example.model")

    assert type(loaded).__name__ == model_type


def test_mantle_models_route_to_the_mantle_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("aws_bedrock_token_generator.provide_token", lambda **_: "token")

    loaded = model.load_model("openai.gpt-oss-120b")

    assert loaded._resolve_client_args()["base_url"] == (
        "https://bedrock-mantle.eu-central-1.api.aws/v1"
    )


def test_cross_region_openai_models_route_to_bedrock_runtime(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    minted: list[str] = []

    def provide_token(*, region: str) -> str:
        minted.append(region)
        return f"token-{len(minted)}"

    monkeypatch.setattr(model, "provide_token", provide_token)

    loaded = model.load_model("global.openai.gpt-5.6-terra")
    client_args = loaded._resolve_client_args()

    assert isinstance(loaded, OpenAIResponsesModel)
    assert loaded.config["params"] == {"reasoning": {"effort": "medium"}}
    assert client_args["base_url"] == "https://bedrock-runtime.eu-central-1.amazonaws.com/openai/v1"
    assert asyncio.run(client_args["api_key"]()) == "token-1"
    assert asyncio.run(client_args["api_key"]()) == "token-2"
    assert minted == ["eu-central-1", "eu-central-1"]


def test_bedrock_runtime_openai_endpoint_requires_a_region(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("AWS_REGION")
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)

    with pytest.raises(ValueError, match="AWS_REGION"):
        model.load_model("global.openai.gpt-5.6-terra")


def test_load_model_rejects_uncatalogued_models() -> None:
    with pytest.raises(ValueError, match="not in the model catalog"):
        model.load_model("example.missing")


def test_rules_injection_follows_the_catalog_opt_out(monkeypatch: pytest.MonkeyPatch) -> None:
    _with_catalog(
        monkeypatch,
        {"provider": "bedrock-runtime", "modelId": "default.model"},
        {"provider": "bedrock-runtime", "modelId": "opt-out.model", "injectRules": False},
    )

    assert model.inject_rules("default.model") is True
    assert model.inject_rules("opt-out.model") is False


def test_load_model_rejects_unknown_api_format(monkeypatch: pytest.MonkeyPatch) -> None:
    _with_catalog(
        monkeypatch,
        {"provider": "bedrock-mantle", "modelId": "example.model", "apiFormat": "unknown"},
    )

    with pytest.raises(ValueError, match="unsupported apiFormat"):
        model.load_model("example.model")


def test_converse_requires_bedrock_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    _with_catalog(monkeypatch, {"provider": "bedrock-mantle", "modelId": "example.model"})

    with pytest.raises(ValueError, match="converse_stream requires bedrock-runtime"):
        model.load_model("example.model")


def test_catalogued_max_tokens_reaches_converse_request() -> None:
    request = _converse_request("global.anthropic.claude-sonnet-5")

    assert (
        request["inferenceConfig"]["maxTokens"]
        == model.model_entry("global.anthropic.claude-sonnet-5")["maxTokens"]
    )


def test_reasoning_snapshot_reaches_converse_request_even_if_catalog_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snapshot = {
        "additionalModelRequestFields": {
            "thinking": {"type": "adaptive"},
            "output_config": {"effort": "max"},
        }
    }
    entry = model.model_entry("global.anthropic.claude-sonnet-5-5")
    entry.pop("reasoning")
    entry["additionalParams"] = {"additionalModelRequestFields": {"thinking": {"type": "adaptive"}}}
    _with_catalog(monkeypatch, entry)
    loaded = model.load_model(
        "global.anthropic.claude-sonnet-5-5", "bedrock-runtime", "adaptive-max", snapshot
    )
    request = loaded.format_request(
        [{"role": "user", "content": [{"text": "Your turn."}]}],
        system_prompt_content=[{"text": "You are Austria."}],
    )
    assert request["additionalModelRequestFields"] == snapshot["additionalModelRequestFields"]


def test_reasoning_level_reaches_responses_request() -> None:
    loaded = model.load_model("global.openai.gpt-5.6-terra", "bedrock-runtime", "high")
    request = loaded._format_request([{"role": "user", "content": [{"text": "Your turn."}]}])
    assert request["reasoning"] == {"effort": "high"}


def test_unconfigured_max_tokens_preserves_sdk_default() -> None:
    request = _converse_request("eu.amazon.nova-pro-v1:0")

    assert "maxTokens" not in request["inferenceConfig"]


def _converse_request(model_id: str) -> dict[str, Any]:
    loaded = model.load_model(model_id)
    tool_spec = {
        "name": "submit_orders",
        "description": "Submit orders.",
        "inputSchema": {"json": {"type": "object", "properties": {}}},
    }
    return cast(
        dict[str, Any],
        loaded.format_request(
            [{"role": "user", "content": [{"text": "Your turn."}]}],
            tool_specs=[tool_spec],
            system_prompt_content=[{"text": "You are Austria."}],
        ),
    )


def test_bedrock_claude_models_inject_prompt_cache_points() -> None:
    request = _converse_request("global.anthropic.claude-sonnet-5")

    assert {"cachePoint": {"type": "default"}} in request["system"]
    assert {"cachePoint": {"type": "default"}} in request["toolConfig"]["tools"]
    assert any("cachePoint" in block for block in request["messages"][-1]["content"])


def test_bedrock_non_claude_models_skip_prompt_cache_points() -> None:
    request = _converse_request("zai.glm-4.7-flash")

    assert json.dumps(request).count("cachePoint") == 0


def test_bedrock_nova_caches_only_the_system_prompt() -> None:
    loaded = model.load_model("eu.amazon.nova-pro-v1:0")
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
        system_prompt_content=model.system_prompt_content(
            "You are Germany.", "eu.amazon.nova-pro-v1:0"
        ),
    )

    assert request["system"] == [
        {"text": "You are Germany."},
        {"cachePoint": {"type": "default"}},
    ]
    assert "cachePoint" not in json.dumps(request["toolConfig"])
    assert "cachePoint" not in json.dumps(request["messages"])


@pytest.mark.parametrize(
    "model_id",
    ["global.anthropic.claude-sonnet-5", "qwen.qwen3-32b", "global.openai.gpt-5.6-terra"],
)
def test_system_prompt_content_is_plain_text_outside_nova_converse(model_id: str) -> None:
    assert model.system_prompt_content("prompt", model_id) == "prompt"
