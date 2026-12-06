"""Provider identity threading through the harness bridge (issue #112)."""

from typing import Any
from unittest.mock import Mock

import pytest

from agents.adapter_types import (
    AgentMalformedOutputError,
    ProviderAuthenticationError,
    ProviderConfigurationError,
    ProviderPolicyViolationError,
)
from agents.harness_bridge import (
    _common,
    negotiation_turn_handler,
    orders_turn_handler,
)
from agents.harness_bridge._common import _additional_instructions, _memory_window_years
from agents.harness_bridge.client import _invoke_once
from agents.harness_bridge.token_usage import ModelInvocationLog, aggregate_token_usage
from agents.runtime_bridge.client import RuntimeInvocation, RuntimeModelInvocation
from config.catalog import AmbiguousModelError

_RUNTIME_ARN = "arn:aws:bedrock-agentcore:eu-central-1:111111111111:runtime/france"
_HARNESS_ARN = "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france"
_HOLD = {"id": "tool-1", "name": "submit_orders", "input": {"orders": [{"type": "HOLD"}]}}


@pytest.fixture(autouse=True)
def _clear_agentcore_client_cache() -> None:
    from agents.harness_bridge import _agentcore_client

    _agentcore_client.cache_clear()


def _invocation(provider: str | None = None) -> RuntimeModelInvocation:
    return RuntimeModelInvocation("call-1", "shared-model", 10, 5, 0, 0, 1, provider=provider)


def _orders_event(**overrides: Any) -> dict[str, Any]:
    return {
        "runtimeArn": _RUNTIME_ARN,
        "harnessArn": "unused",
        "gameId": "game-123",
        "power": "FRANCE",
        "modelId": "shared-model",
        "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
        "config": {
            "timing": {
                "orderRetryLimit": 2,
                "modelCallTimeoutSeconds": 90,
                "maxMessagesPerAgentPerRound": 3,
            }
        },
        **overrides,
    }


def _patch_orders(monkeypatch: pytest.MonkeyPatch, runtime_call: Mock) -> Mock:
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.client.invoke_runtime_once", runtime_call)
    monkeypatch.setattr("agents.harness_bridge.orders.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)
    return write_frames_mock


def test_invoke_once_forwards_provider_and_records_it_on_the_log(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime_call = Mock(return_value=RuntimeInvocation([_HOLD], "", [_invocation("ollama-cloud")]))
    monkeypatch.setattr("agents.harness_bridge.client.invoke_runtime_once", runtime_call)
    log = ModelInvocationLog()

    _invoke_once(
        harness_arn=_RUNTIME_ARN,
        game_id="game-123",
        power="FRANCE",
        model_id="shared-model",
        provider="ollama-cloud",
        messages=[],
        model_invocations=log,
    )

    assert runtime_call.call_args.kwargs["provider"] == "ollama-cloud"
    assert runtime_call.call_args.kwargs["model_id"] == "shared-model"
    assert log.provider == "ollama-cloud"


def test_a_confirmation_may_return_no_tool_calls_but_a_turn_may_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime_call = Mock(return_value=RuntimeInvocation([], "Done.", []))
    monkeypatch.setattr("agents.harness_bridge.client.invoke_runtime_once", runtime_call)

    def invoke(stage: str) -> list[dict[str, Any]]:
        return _invoke_once(
            harness_arn=_RUNTIME_ARN,
            game_id="g",
            power="FRANCE",
            model_id="m",
            messages=[],
            stage=stage,
        )

    assert invoke("CONFIRMATION") == []
    with pytest.raises(AgentMalformedOutputError, match="no tool use"):
        invoke("TURN")


def test_orders_handler_uses_one_provider_for_every_runtime_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime_call = Mock(
        side_effect=[
            RuntimeInvocation([_HOLD], "", [_invocation("ollama-cloud")]),
            RuntimeInvocation([_HOLD], "", [_invocation("ollama-cloud")]),
            RuntimeInvocation([], "", []),
        ]
    )
    write_frames_mock = _patch_orders(monkeypatch, runtime_call)
    # The first sheet is illegal, so the second call is a correction and the third a confirmation.
    monkeypatch.setattr(
        "agents.harness_bridge.orders._validate_orders", Mock(side_effect=["illegal", None])
    )

    event = _orders_event(provider="ollama-cloud")
    event["config"]["powers"] = {
        "FRANCE": {"reasoningLevel": "high", "reasoningParams": {"reasoning": {"effort": "high"}}}
    }
    orders_turn_handler(event, None)

    assert runtime_call.call_count == 3
    assert [call.kwargs["provider"] for call in runtime_call.call_args_list] == ["ollama-cloud"] * 3
    assert [call.kwargs["reasoning_config"] for call in runtime_call.call_args_list] == [
        {"level": "high", "params": {"reasoning": {"effort": "high"}}}
    ] * 3
    assert [call.kwargs["stage"] for call in runtime_call.call_args_list][-1] == "CONFIRMATION"
    token_usage = write_frames_mock.call_args.args[1][0]["payload"]["tokenUsage"]
    assert token_usage["provider"] == "ollama-cloud"
    assert token_usage["modelId"] == "shared-model"


def test_orders_handler_salvage_confirmation_uses_the_same_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime_call = Mock(
        side_effect=[
            RuntimeInvocation([_HOLD], "", [_invocation("huggingface")]),
            RuntimeInvocation([], "", []),
        ]
    )
    _patch_orders(monkeypatch, runtime_call)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", Mock())
    monkeypatch.setattr(
        "agents.harness_bridge.orders._validate_orders", Mock(return_value="illegal")
    )
    monkeypatch.setattr(
        "agents.harness_bridge.validation._validate_partial",
        Mock(return_value=[{"order": {"type": "HOLD"}}]),
    )

    result = orders_turn_handler(
        _orders_event(
            provider="huggingface",
            config={"timing": {"orderRetryLimit": 0, "modelCallTimeoutSeconds": 90}},
        ),
        None,
    )

    assert result["orders"] == [{"type": "HOLD"}]
    assert [call.kwargs["provider"] for call in runtime_call.call_args_list] == ["huggingface"] * 2


def test_legacy_event_without_provider_still_works(monkeypatch: pytest.MonkeyPatch) -> None:
    runtime_call = Mock(
        side_effect=[RuntimeInvocation([_HOLD], "", [_invocation()]), RuntimeInvocation([], "", [])]
    )
    write_frames_mock = _patch_orders(monkeypatch, runtime_call)
    monkeypatch.setattr("agents.harness_bridge.orders._validate_orders", Mock(return_value=None))

    orders_turn_handler(_orders_event(), None)

    assert [call.kwargs["provider"] for call in runtime_call.call_args_list] == [None, None]
    assert "provider" not in write_frames_mock.call_args.args[1][0]["payload"]["tokenUsage"]


def test_negotiation_handler_forwards_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    runtime_call = Mock(
        return_value=RuntimeInvocation(
            [{"id": "tool-1", "name": "diary_entry", "input": {}}], "", []
        )
    )
    monkeypatch.setattr("agents.harness_bridge.client.invoke_runtime_once", runtime_call)
    monkeypatch.setattr("agents.harness_bridge.negotiation.load_inbox", Mock(return_value=[]))
    monkeypatch.setattr("agents.harness_bridge.negotiation.write_frames", Mock())
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", Mock())

    negotiation_turn_handler(_orders_event(provider="ollama-cloud"), None)

    assert runtime_call.call_args_list
    assert {call.kwargs["provider"] for call in runtime_call.call_args_list} == {"ollama-cloud"}


@pytest.mark.parametrize(
    ("stop_reason", "error", "message"),
    [
        (
            "provider_not_configured",
            ProviderConfigurationError,
            "Provider is not configured for this deployment",
        ),
        (
            "provider_auth_failed",
            ProviderAuthenticationError,
            "Provider rejected the configured credentials",
        ),
        (
            "provider_policy_violation",
            ProviderPolicyViolationError,
            "Provider rejected the request as a policy violation",
        ),
    ],
)
def test_provider_stop_reasons_raise_typed_errors_after_recording_the_call(
    monkeypatch: pytest.MonkeyPatch, stop_reason: str, error: type[Exception], message: str
) -> None:
    monkeypatch.setattr(
        "agents.harness_bridge.client.invoke_runtime_once",
        Mock(return_value=RuntimeInvocation([], "", [], stop_reason=stop_reason)),
    )
    log = ModelInvocationLog()

    with pytest.raises(error, match=message) as raised:
        _invoke_once(
            harness_arn=_RUNTIME_ARN,
            game_id="game-123",
            power="FRANCE",
            model_id="shared-model",
            provider="ollama-cloud",
            messages=[],
            model_invocations=log,
        )

    assert not isinstance(raised.value, AgentMalformedOutputError)
    assert log.provider == "ollama-cloud"


@pytest.mark.parametrize(
    ("stop_reason", "reason"),
    [
        ("provider_not_configured", "PROVIDER_NOT_CONFIGURED"),
        ("provider_auth_failed", "PROVIDER_AUTH_FAILED"),
        ("provider_policy_violation", "PROVIDER_POLICY_VIOLATION"),
    ],
)
@pytest.mark.parametrize("handler", [orders_turn_handler, negotiation_turn_handler])
def test_provider_failures_degrade_with_a_reason_without_retrying_or_falling_back(
    monkeypatch: pytest.MonkeyPatch, handler: Any, stop_reason: str, reason: str
) -> None:
    runtime_call = Mock(return_value=RuntimeInvocation([], "", [], stop_reason=stop_reason))
    monkeypatch.setattr("agents.harness_bridge.client.invoke_runtime_once", runtime_call)
    monkeypatch.setattr("agents.harness_bridge.negotiation.load_inbox", Mock(return_value=[]))
    write_frames_mock = Mock()
    for module in ("orders", "negotiation", "validation", "degrade"):
        monkeypatch.setattr(f"agents.harness_bridge.{module}.write_frames", write_frames_mock)

    handler(_orders_event(provider="ollama-cloud"), None)

    assert runtime_call.call_count == 1
    assert runtime_call.call_args.kwargs["provider"] == "ollama-cloud"
    frames = [frame for call in write_frames_mock.call_args_list for frame in call.args[1]]
    degraded = [frame for frame in frames if frame["type"] == "DEGRADED_EVENT"]
    assert [frame["payload"]["reason"] for frame in degraded] == [reason]


def _catalog_with_collision() -> list[dict[str, Any]]:
    return [
        {"provider": "bedrock-runtime", "modelId": "shared-model", "maxTokens": 1111},
        {"provider": "bedrock-mantle", "modelId": "shared-model", "maxTokens": 2222},
        {"provider": "bedrock-runtime", "modelId": "solo-model", "maxTokens": 3333},
        {"provider": "ollama-cloud", "modelId": "external-only", "maxTokens": 4444},
        {"provider": "bedrock-runtime", "modelId": "external-only", "maxTokens": 5555},
    ]


def _harness_client(monkeypatch: pytest.MonkeyPatch) -> Mock:
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": [
            {
                "contentBlockStart": {
                    "contentBlockIndex": 0,
                    "start": {"toolUse": {"toolUseId": "tool-1", "name": "submit_orders"}},
                }
            },
            {
                "contentBlockDelta": {
                    "contentBlockIndex": 0,
                    "delta": {"toolUse": {"input": '{"orders":[]}'}},
                }
            },
        ]
    }
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    return harness_client


def _invoke_harness(model_id: str, provider: str | None) -> list[dict[str, Any]]:
    return _invoke_once(
        harness_arn=_HARNESS_ARN,
        game_id="game-123",
        power="FRANCE",
        model_id=model_id,
        provider=provider,
        messages=[],
    )


@pytest.mark.parametrize(
    ("provider", "max_tokens"), [("bedrock-runtime", 1111), ("bedrock-mantle", 2222)]
)
def test_harness_path_selects_the_catalog_entry_for_the_provider_model_pair(
    monkeypatch: pytest.MonkeyPatch, provider: str, max_tokens: int
) -> None:
    monkeypatch.setattr(_common, "_catalog", _catalog_with_collision)
    harness_client = _harness_client(monkeypatch)

    _invoke_harness("shared-model", provider)

    model = harness_client.invoke_harness.call_args.kwargs["model"]
    assert model["bedrockModelConfig"]["maxTokens"] == max_tokens


def test_harness_uses_the_saved_reasoning_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_common, "_catalog", _catalog_with_collision)
    harness_client = _harness_client(monkeypatch)
    snapshot = {"reasoning": {"effort": "high"}}
    _invoke_once(
        harness_arn=_HARNESS_ARN,
        game_id="game-123",
        power="FRANCE",
        model_id="shared-model",
        provider="bedrock-runtime",
        messages=[],
        reasoning_config={"level": "high", "params": snapshot},
    )
    assert (
        harness_client.invoke_harness.call_args.kwargs["model"]["bedrockModelConfig"][
            "additionalParams"
        ]
        == snapshot
    )


def test_harness_path_resolves_an_unambiguous_legacy_model_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(_common, "_catalog", _catalog_with_collision)
    harness_client = _harness_client(monkeypatch)

    _invoke_harness("solo-model", None)

    model = harness_client.invoke_harness.call_args.kwargs["model"]
    assert model["bedrockModelConfig"]["maxTokens"] == 3333


def test_harness_path_rejects_an_ambiguous_legacy_model_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(_common, "_catalog", _catalog_with_collision)
    harness_client = _harness_client(monkeypatch)

    with pytest.raises(AmbiguousModelError, match="several providers"):
        _invoke_harness("shared-model", None)

    harness_client.invoke_harness.assert_not_called()


@pytest.mark.parametrize(
    ("model_id", "provider"),
    [("external-only", "ollama-cloud"), ("anything", "huggingface")],
)
def test_harness_path_rejects_external_providers(
    monkeypatch: pytest.MonkeyPatch, model_id: str, provider: str
) -> None:
    monkeypatch.setattr(_common, "_catalog", _catalog_with_collision)
    harness_client = _harness_client(monkeypatch)

    with pytest.raises(ProviderConfigurationError):
        _invoke_harness(model_id, provider)

    harness_client.invoke_harness.assert_not_called()


def test_harness_path_rejects_a_legacy_model_id_served_only_externally(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        _common,
        "_catalog",
        lambda: [{"provider": "ollama-cloud", "modelId": "external-only", "maxTokens": 4444}],
    )
    harness_client = _harness_client(monkeypatch)

    with pytest.raises(ProviderConfigurationError):
        _invoke_harness("external-only", None)

    harness_client.invoke_harness.assert_not_called()


def test_token_usage_includes_provider_next_to_model_id() -> None:
    usage = aggregate_token_usage([_invocation("ollama-cloud")])

    assert usage is not None
    assert usage["modelId"] == "shared-model"
    assert usage["provider"] == "ollama-cloud"


def test_token_usage_for_failed_calls_falls_back_to_the_log_provider() -> None:
    log = ModelInvocationLog()
    log.failed_calls = 1
    log.model_id = "shared-model"
    log.provider = "huggingface"

    usage = aggregate_token_usage(log)

    assert usage is not None
    assert usage["provider"] == "huggingface"


def test_token_usage_omits_provider_when_unknown() -> None:
    usage = aggregate_token_usage([_invocation()])

    assert usage is not None
    assert "provider" not in usage


def test_orders_handler_forwards_the_power_memory_window(monkeypatch: pytest.MonkeyPatch) -> None:
    runtime_call = Mock(
        side_effect=[RuntimeInvocation([_HOLD], "", [_invocation()]), RuntimeInvocation([], "", [])]
    )
    _patch_orders(monkeypatch, runtime_call)
    monkeypatch.setattr("agents.harness_bridge.orders._validate_orders", Mock(return_value=None))
    event = _orders_event()
    event["config"] = {
        **event["config"],
        "powers": {"FRANCE": {"memoryWindowYears": 2}, "ITALY": {"memoryWindowYears": 9}},
    }

    orders_turn_handler(event, None)

    assert [call.kwargs["memory_window_years"] for call in runtime_call.call_args_list] == [2, 2]


def test_event_without_a_memory_window_forwards_none(monkeypatch: pytest.MonkeyPatch) -> None:
    runtime_call = Mock(
        side_effect=[RuntimeInvocation([_HOLD], "", [_invocation()]), RuntimeInvocation([], "", [])]
    )
    _patch_orders(monkeypatch, runtime_call)
    monkeypatch.setattr("agents.harness_bridge.orders._validate_orders", Mock(return_value=None))

    orders_turn_handler(_orders_event(), None)

    assert [call.kwargs["memory_window_years"] for call in runtime_call.call_args_list] == [
        None
    ] * 2


@pytest.mark.parametrize(
    ("value", "expected"), [(3.0, 3), (3, 3), (2.5, None), (True, None), ("3", None), (None, None)]
)
def test_memory_window_years_normalizes_integral_floats(
    value: object, expected: int | None
) -> None:
    event = {"power": "FRANCE", "config": {"powers": {"FRANCE": {"memoryWindowYears": value}}}}

    assert _memory_window_years(event) == expected


def test_orders_handler_forwards_the_power_additional_instructions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime_call = Mock(
        side_effect=[RuntimeInvocation([_HOLD], "", [_invocation()]), RuntimeInvocation([], "", [])]
    )
    _patch_orders(monkeypatch, runtime_call)
    monkeypatch.setattr("agents.harness_bridge.orders._validate_orders", Mock(return_value=None))
    event = _orders_event()
    event["config"] = {
        **event["config"],
        "powers": {
            "FRANCE": {"additionalInstructions": "Be bold."},
            "ITALY": {"additionalInstructions": "Be shy."},
        },
    }

    orders_turn_handler(event, None)

    assert [call.kwargs["additional_instructions"] for call in runtime_call.call_args_list] == [
        "Be bold."
    ] * 2


@pytest.mark.parametrize("value", [None, "", "  ", 3])
def test_missing_or_blank_additional_instructions_forward_none(value: object) -> None:
    event = {"power": "FRANCE", "config": {"powers": {"FRANCE": {"additionalInstructions": value}}}}

    assert _additional_instructions(event) is None
