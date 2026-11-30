import io
import json
from typing import Any
from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError

from agents.adapter_types import AgentMalformedOutputError, BedrockThrottlingError
from agents.runtime_bridge.client import _agentcore_runtime_client, invoke_runtime_once


@pytest.fixture(autouse=True)
def _clear_runtime_client_cache() -> None:
    _agentcore_runtime_client.cache_clear()


def _response(payload: dict[str, object]) -> dict[str, object]:
    return {
        "contentType": "application/json",
        "response": [json.dumps(payload).encode("utf-8")],
    }


def _payload() -> dict[str, object]:
    return {
        "schemaVersion": "1.0",
        "toolCalls": [{"id": "tool-1", "name": "submit_orders", "input": {"orders": []}}],
        "textOutput": "",
        "modelInvocations": [
            {
                "invocationId": "model-call-1",
                "modelId": "eu.anthropic.claude-sonnet-5",
                "inputTokens": 100,
                "outputTokens": 20,
                "cacheReadInputTokens": 5,
                "cacheWriteInputTokens": 3,
                "latencyMs": 412,
            }
        ],
    }


def test_invokes_runtime_with_harness_messages(monkeypatch: pytest.MonkeyPatch) -> None:
    runtime_client = Mock()
    runtime_client.invoke_agent_runtime.return_value = _response(_payload())
    monkeypatch.setattr(
        "agents.runtime_bridge.client.boto3.client", Mock(return_value=runtime_client)
    )

    result = invoke_runtime_once(
        runtime_arn="arn:aws:bedrock-agentcore:eu-central-1:111111111111:runtime/test",
        game_id="game-123",
        power="FRANCE",
        stage="ORDERS",
        logical_turn_id="game-123:1901-SPRING:ORDERS:FRANCE",
        messages=[{"role": "user", "content": [{"text": "Submit your orders."}]}],
        timeout_s=90,
        model_id="eu.anthropic.claude-sonnet-5",
    )

    assert result.tool_calls == [{"id": "tool-1", "name": "submit_orders", "input": {"orders": []}}]
    assert result.model_invocations[0].input_tokens == 100
    request = runtime_client.invoke_agent_runtime.call_args.kwargs
    assert request["agentRuntimeArn"].endswith("runtime/test")
    assert request["contentType"] == "application/json"
    assert request["accept"] == "application/json"
    assert json.loads(request["payload"]) == {
        "schemaVersion": "1.0",
        "logicalTurnId": "game-123:1901-SPRING:ORDERS:FRANCE",
        "messages": [{"role": "user", "content": [{"text": "Submit your orders."}]}],
        "role": "FRANCE",
        "stage": "ORDERS",
        "actorId": "GAME-game-123-POWER-FRANCE-XXXXXXX",
        "timeoutSeconds": 90,
        "modelId": "eu.anthropic.claude-sonnet-5",
    }


def test_accepts_streaming_body_response(monkeypatch: pytest.MonkeyPatch) -> None:
    runtime_client = Mock()
    runtime_client.invoke_agent_runtime.return_value = {
        "contentType": "application/json",
        "response": io.BytesIO(json.dumps(_payload()).encode("utf-8")),
    }
    monkeypatch.setattr(
        "agents.runtime_bridge.client.boto3.client", Mock(return_value=runtime_client)
    )

    result = invoke_runtime_once(
        runtime_arn="runtime",
        game_id="game",
        power="FRANCE",
        stage="ORDERS",
        logical_turn_id="turn",
        messages=[{"role": "user", "content": [{"text": "prompt"}]}],
        timeout_s=90,
    )

    assert result.model_invocations[0].latency_ms == 412


def test_rejects_malformed_runtime_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    runtime_client = Mock()
    invalid_payload = _payload()
    invalid_payload["toolCalls"] = [{"id": "tool-1", "name": "submit_orders", "input": []}]
    runtime_client.invoke_agent_runtime.return_value = _response(invalid_payload)
    monkeypatch.setattr(
        "agents.runtime_bridge.client.boto3.client", Mock(return_value=runtime_client)
    )

    with pytest.raises(AgentMalformedOutputError, match="malformed response"):
        invoke_runtime_once(
            runtime_arn="runtime",
            game_id="game",
            power="FRANCE",
            stage="ORDERS",
            logical_turn_id="turn",
            messages=[{"role": "user", "content": [{"text": "prompt"}]}],
            timeout_s=90,
        )


def test_maps_runtime_throttling(monkeypatch: pytest.MonkeyPatch) -> None:
    runtime_client = Mock()
    runtime_client.invoke_agent_runtime.side_effect = ClientError(
        {"Error": {"Code": "ThrottlingException", "Message": "slow down"}}, "InvokeAgentRuntime"
    )
    monkeypatch.setattr(
        "agents.runtime_bridge.client.boto3.client", Mock(return_value=runtime_client)
    )

    with pytest.raises(BedrockThrottlingError):
        invoke_runtime_once(
            runtime_arn="runtime",
            game_id="game",
            power="FRANCE",
            stage="ORDERS",
            logical_turn_id="turn",
            messages=[{"role": "user", "content": [{"text": "prompt"}]}],
            timeout_s=90,
        )


@pytest.mark.parametrize("stop_reason", ["max_tokens", "model_unavailable", "agent_busy", None])
def test_parses_optional_stop_reason(
    monkeypatch: pytest.MonkeyPatch,
    stop_reason: str | None,
) -> None:
    payload = _payload()
    payload["stopReason"] = stop_reason
    payload["toolCalls"] = []
    client = Mock()
    client.invoke_agent_runtime.return_value = _response(payload)
    monkeypatch.setattr("agents.runtime_bridge.client.boto3.client", Mock(return_value=client))

    result = invoke_runtime_once(
        runtime_arn="runtime",
        game_id="game",
        power="AUSTRIA",
        stage="TURN",
        logical_turn_id="turn",
        messages=[],
        timeout_s=90,
    )

    assert result.stop_reason == stop_reason
    assert result.model_invocations[0].output_tokens == 20


def test_rejects_unknown_stop_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = _payload()
    payload["stopReason"] = "unrecognized"
    client = Mock()
    client.invoke_agent_runtime.return_value = _response(payload)
    monkeypatch.setattr("agents.runtime_bridge.client.boto3.client", Mock(return_value=client))

    with pytest.raises(AgentMalformedOutputError, match="unsupported Runtime stopReason"):
        invoke_runtime_once(
            runtime_arn="runtime",
            game_id="game",
            power="AUSTRIA",
            stage="TURN",
            logical_turn_id="turn",
            messages=[],
            timeout_s=90,
        )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(2, 2), (0, 0), (None, None), (-1, None), ("2", None), (True, None), (1.5, None)],
)
def test_parses_failed_model_calls_leniently(
    monkeypatch: pytest.MonkeyPatch, raw: object, expected: int | None
) -> None:
    payload = _payload()
    if raw is not None:
        payload["failedModelCalls"] = raw
    client = Mock()
    client.invoke_agent_runtime.return_value = _response(payload)
    monkeypatch.setattr("agents.runtime_bridge.client.boto3.client", Mock(return_value=client))

    result = invoke_runtime_once(
        runtime_arn="runtime",
        game_id="game",
        power="AUSTRIA",
        stage="TURN",
        logical_turn_id="turn",
        messages=[],
        timeout_s=90,
    )

    assert result.failed_model_calls == expected


def _invoke(
    monkeypatch: pytest.MonkeyPatch, payload: dict[str, object], **kwargs: object
) -> tuple[Any, ...]:
    client = Mock()
    client.invoke_agent_runtime.return_value = _response(payload)
    monkeypatch.setattr("agents.runtime_bridge.client.boto3.client", Mock(return_value=client))
    result = invoke_runtime_once(
        runtime_arn="runtime",
        game_id="game",
        power="AUSTRIA",
        stage="TURN",
        logical_turn_id="turn",
        messages=[],
        timeout_s=90,
        **kwargs,  # type: ignore[arg-type]
    )
    return result, client


def test_provider_is_sent_with_the_model_id_and_bound_to_reported_usage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result, client = _invoke(
        monkeypatch, _payload(), model_id="eu.anthropic.claude-sonnet-5", provider="bedrock-runtime"
    )

    sent = json.loads(client.invoke_agent_runtime.call_args.kwargs["payload"])
    assert sent["provider"] == "bedrock-runtime"
    assert result.model_invocations[0].provider == "bedrock-runtime"


def test_memory_window_is_sent_when_set(monkeypatch: pytest.MonkeyPatch) -> None:
    _, client = _invoke(monkeypatch, _payload(), memory_window_years=3)

    sent = json.loads(client.invoke_agent_runtime.call_args.kwargs["payload"])
    assert sent["memoryWindowYears"] == 3


def test_memory_window_is_omitted_when_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    _, client = _invoke(monkeypatch, _payload())

    assert "memoryWindowYears" not in json.loads(
        client.invoke_agent_runtime.call_args.kwargs["payload"]
    )


def test_provider_is_omitted_from_legacy_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    _, client = _invoke(monkeypatch, _payload())

    assert "provider" not in json.loads(client.invoke_agent_runtime.call_args.kwargs["payload"])


def test_runtime_reporting_a_different_provider_is_malformed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = _payload()
    payload["modelInvocations"][0]["provider"] = "huggingface"  # type: ignore[index]

    with pytest.raises(AgentMalformedOutputError, match="provider"):
        _invoke(monkeypatch, payload, model_id="m", provider="ollama-cloud")


@pytest.mark.parametrize(
    "stop_reason",
    ["provider_not_configured", "provider_auth_failed", "provider_policy_violation"],
)
def test_accepts_provider_failure_stop_reasons(
    monkeypatch: pytest.MonkeyPatch, stop_reason: str
) -> None:
    payload = _payload()
    payload["stopReason"] = stop_reason
    payload["toolCalls"] = []

    result, _ = _invoke(monkeypatch, payload)

    assert result.stop_reason == stop_reason
