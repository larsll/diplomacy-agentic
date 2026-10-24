import json
from copy import deepcopy
from typing import Any
from unittest.mock import Mock

import pytest

import agents.harness_bridge as bridge
from agents.adapter_types import AgentTimeoutError, BedrockThrottlingError
from agents.harness_bridge import builds_turn_handler, orders_turn_handler
from agents.runtime_bridge.attempts import (
    logical_request_id,
    persist_model_attempts,
    with_model_request_context,
)
from agents.runtime_bridge.client import (
    RuntimeInvocation,
    RuntimeModelAttempt,
    RuntimeModelInvocation,
    _parse_runtime_response,
)


def _event() -> dict[str, Any]:
    return {
        "runtimeArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:runtime/france",
        "harnessArn": "unused",
        "gameId": "game-123",
        "power": "FRANCE",
        "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
        "config": {"timing": {"orderRetryLimit": 2, "modelCallTimeoutSeconds": 90}},
    }


def _response(
    invocation_id: str,
    *,
    tool_calls: list[dict[str, Any]] | None = None,
    stop_reason: str | None = None,
) -> RuntimeInvocation:
    return RuntimeInvocation(
        tool_calls=tool_calls or [],
        text_output="",
        model_invocations=[],
        stop_reason=stop_reason,
        model_attempts=[RuntimeModelAttempt(invocation_id, "same-model")],
    )


def _orders_call() -> list[dict[str, Any]]:
    return [
        {
            "id": "order",
            "name": "submit_orders",
            "input": {"orders": [{"type": "HOLD", "location": "PAR"}]},
        }
    ]


@pytest.mark.parametrize("recover", [True, False])
@pytest.mark.parametrize("failure", ["missing_tool", "illegal", "max_tokens"])
def test_actual_additional_calls_survive_recovery_or_fallback(
    monkeypatch: pytest.MonkeyPatch, recover: bool, failure: str
) -> None:
    total = 2 if recover else 3
    responses = [
        _response(
            f"call-{index}",
            tool_calls=_orders_call() if failure == "illegal" else [],
            stop_reason="max_tokens" if failure == "max_tokens" else None,
        )
        for index in range(total)
    ]
    if recover:
        responses[-1] = _response("call-1", tool_calls=_orders_call())
        responses.append(RuntimeInvocation([], "", []))  # Persistence-only confirmation.
    runtime = Mock(side_effect=responses)
    telemetry = Mock()
    outcomes = Mock()
    monkeypatch.setattr("agents.harness_bridge.client.invoke_runtime_once", runtime)
    monkeypatch.setattr("agents.runtime_bridge.attempts.write_frames", telemetry)
    monkeypatch.setattr("agents.harness_bridge.orders.write_frames", outcomes)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", outcomes)
    monkeypatch.setattr(
        "agents.harness_bridge.orders._salvage_valid_orders", Mock(return_value=(None, []))
    )
    validation: list[str | None] = (
        [None] if failure != "illegal" else ["Illegal order"] * (total - int(recover))
    )
    if failure == "illegal" and recover:
        validation.append(None)
    monkeypatch.setattr(
        "agents.harness_bridge.orders._validate_orders",
        Mock(side_effect=validation if failure == "illegal" else None, return_value=None),
    )

    orders_turn_handler(_event(), None)

    frames = [frame for call in telemetry.call_args_list for frame in call.args[1]]
    assert len(frames) == total
    assert {frame["type"] for frame in frames} == {"MODEL_ATTEMPT"}
    payloads = [frame["payload"] for frame in frames]
    assert len({payload["requestId"] for payload in payloads}) == 1
    assert {payload["invocationId"] for payload in payloads} == {
        f"call-{index}" for index in range(total)
    }
    assert {payload["modelId"] for payload in payloads} == {"same-model"}
    assert {payload["stage"] for payload in payloads} == {"ORDERS"}
    assert {payload["power"] for payload in payloads} == {"FRANCE"}
    # Retry count is distinct invocations minus one; never count the initial call.
    assert len(payloads) - 1 == (1 if recover else 2)
    assert "retryReason" not in payloads[0]
    assert [payload["retryReason"] for payload in payloads[1:]] == ["CONTENT"] * (total - 1)
    assert runtime.call_args_list[0].kwargs["retry_reason"] is None
    assert all(call.kwargs["retry_reason"] == "CONTENT" for call in runtime.call_args_list[1:total])
    assert runtime.call_count == total + int(recover)
    assert len({call.kwargs["logical_turn_id"] for call in runtime.call_args_list}) == 1
    assert runtime.call_args_list[0].kwargs["logical_turn_id"] == payloads[0]["requestId"]
    terminal = outcomes.call_args.args[1][0]
    assert terminal["type"] == ("ORDER_SUBMITTED" if recover else "DEGRADED_EVENT")
    if not recover:
        assert terminal["payload"]["reason"] == (
            "ILLEGAL_ORDER" if failure == "illegal" else "MALFORMED_OUTPUT"
        )


def test_native_sfn_retries_keep_request_identity_and_persist_before_raising(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = Mock(
        side_effect=[
            _response("throttled", stop_reason="model_unavailable"),
            _response("recovered", tool_calls=_orders_call()),
            RuntimeInvocation([], "", []),
        ]
    )
    telemetry = Mock()
    monkeypatch.setattr("agents.harness_bridge.client.invoke_runtime_once", runtime)
    monkeypatch.setattr("agents.runtime_bridge.attempts.write_frames", telemetry)
    monkeypatch.setattr("agents.harness_bridge.orders.write_frames", Mock())
    monkeypatch.setattr("agents.harness_bridge.orders._validate_orders", Mock(return_value=None))
    event = _event()
    with pytest.raises(BedrockThrottlingError):
        orders_turn_handler(event, Mock(aws_request_id="lambda-1"))
    assert telemetry.call_args.args[1][0]["payload"]["invocationId"] == "throttled"
    assert logical_request_id() is None

    # Native Task Retry replays the same payload with a new Lambda invocation context.
    orders_turn_handler(deepcopy(event), Mock(aws_request_id="lambda-2"))

    frames = [frame for call in telemetry.call_args_list for frame in call.args[1]]
    assert len(frames) == 2
    assert len({frame["payload"]["requestId"] for frame in frames}) == 1
    assert len({frame["payload"]["invocationId"] for frame in frames}) == 2
    assert logical_request_id() is None


def test_blocked_builds_emit_no_attempt_without_a_model_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = Mock()
    attempts = Mock()
    outcomes = Mock()
    monkeypatch.setattr("agents.harness_bridge.client.invoke_runtime_once", runtime)
    monkeypatch.setattr("agents.runtime_bridge.attempts.write_frames", attempts)
    monkeypatch.setattr("agents.harness_bridge.builds.write_frames", outcomes)
    event = {
        **_event(),
        "requiredCount": 1,
        "availableBuildLocations": [],
        "gameState": {"map": "standard", "phase": "1904-WINTER-ADJUSTMENT"},
    }

    result = builds_turn_handler(event, None)

    assert result == {"power": "FRANCE", "orders": []}
    runtime.assert_not_called()
    attempts.assert_not_called()
    assert outcomes.call_args.args[1][0]["payload"]["blockedReason"] == "NO_FREE_HOME_CENTER"
    assert logical_request_id() is None


@pytest.mark.parametrize(
    "stage", ["NEGOTIATION", "ORDERS", "RETREATS", "BUILDS", "DIARY", "NARRATOR"]
)
def test_all_six_public_handlers_preserve_attempt_identity_on_sfn_reexecution(
    monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    runtime = Mock(return_value=_response("observed-call", stop_reason="model_unavailable"))
    frames = Mock()
    monkeypatch.setattr("agents.harness_bridge.client.invoke_runtime_once", runtime)
    monkeypatch.setattr("agents.runtime_bridge.attempts.write_frames", frames)
    monkeypatch.setattr("agents.harness_bridge.negotiation.load_inbox", Mock(return_value=[]))
    monkeypatch.setattr(
        f"agents.harness_bridge.{stage.lower()}._render_turn_context", Mock(return_value="Act.")
    )
    handler = getattr(bridge, f"{stage.lower()}_turn_handler")
    event = _event()
    event["round"] = 2
    event["config"]["timing"]["maxMessagesPerAgentPerRound"] = 3
    if stage == "NARRATOR":
        del event["power"]

    for attempt in range(2):
        with pytest.raises(BedrockThrottlingError):
            handler(deepcopy(event), Mock(aws_request_id=f"lambda-{attempt}"))

    payloads = [call.args[1][0]["payload"] for call in frames.call_args_list]
    assert len(payloads) == 2
    assert payloads[0] == payloads[1]  # Reused telemetry retains deduplicable IDs.
    assert payloads[0]["stage"] == stage
    assert payloads[0]["power"] == ("NARRATOR" if stage == "NARRATOR" else "FRANCE")
    assert runtime.call_count == 2
    assert logical_request_id() is None


def test_mixed_sfn_retry_correction_and_replayed_processing_share_one_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    success = _response("success", tool_calls=_orders_call())
    runtime = Mock(
        side_effect=[
            _response("throttled", stop_reason="model_unavailable"),
            _response("malformed"),
            success,
            RuntimeInvocation([], "", []),
            success,  # Reprocessing the same observed response must retain its invocation ID.
            RuntimeInvocation([], "", []),
        ]
    )
    frames = Mock()
    monkeypatch.setattr("agents.harness_bridge.client.invoke_runtime_once", runtime)
    monkeypatch.setattr("agents.runtime_bridge.attempts.write_frames", frames)
    monkeypatch.setattr("agents.harness_bridge.orders._validate_orders", Mock(return_value=None))
    monkeypatch.setattr("agents.harness_bridge.orders.write_frames", Mock())
    with pytest.raises(BedrockThrottlingError):
        orders_turn_handler(_event(), None)
    first = orders_turn_handler(_event(), None)
    replay = orders_turn_handler(_event(), None)

    assert replay == first
    payloads = [call.args[1][0]["payload"] for call in frames.call_args_list]
    assert len({payload["requestId"] for payload in payloads}) == 1
    assert [payload["invocationId"] for payload in payloads] == [
        "throttled",
        "malformed",
        "success",
        "success",
    ]
    assert len({payload["invocationId"] for payload in payloads}) - 1 == 2


def test_bridge_correction_preserves_runtime_mixed_reasons(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    correction = _response("corrected", tool_calls=_orders_call())
    correction.model_attempts[:] = [
        RuntimeModelAttempt("correction", "model", "CONTENT"),
        RuntimeModelAttempt("throttled-retry", "model", "TECHNICAL"),
        RuntimeModelAttempt("unknown-retry", "model", "UNKNOWN"),
    ]
    runtime = Mock(side_effect=[_response("malformed"), correction])
    frames = Mock()
    monkeypatch.setattr("agents.harness_bridge.client.invoke_runtime_once", runtime)
    monkeypatch.setattr("agents.runtime_bridge.attempts.write_frames", frames)
    monkeypatch.setattr("agents.harness_bridge.orders._validate_orders", Mock(return_value=None))
    monkeypatch.setattr("agents.harness_bridge.orders._send_confirmation", Mock())
    monkeypatch.setattr("agents.harness_bridge.orders.write_frames", Mock())

    orders_turn_handler(_event(), None)

    payloads = [frame["payload"] for call in frames.call_args_list for frame in call.args[1]]
    assert [payload.get("retryReason") for payload in payloads] == [
        None,
        "CONTENT",
        "TECHNICAL",
        "UNKNOWN",
    ]
    assert len({payload["requestId"] for payload in payloads}) == 1


@pytest.mark.parametrize("failure", ["malformed", "illegal", "timeout", "valid_empty"])
def test_build_forfeiture_reask_uses_its_trigger_not_a_stale_correction_reason(
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    empty = _orders_call()
    empty[0]["input"]["orders"] = []
    second: RuntimeInvocation | Exception = _response(
        "second", tool_calls=empty if failure == "valid_empty" else []
    )
    first = _response("first")
    if failure == "illegal":
        first = _response("first", tool_calls=_orders_call())
        second = _response("second", tool_calls=_orders_call())
    elif failure == "timeout":
        second = AgentTimeoutError("timed out")
    runtime = Mock(side_effect=[first, second, _response("forfeit", tool_calls=empty)])
    frames = Mock()
    monkeypatch.setattr("agents.harness_bridge.client.invoke_runtime_once", runtime)
    monkeypatch.setattr("agents.runtime_bridge.attempts.write_frames", frames)
    monkeypatch.setattr(
        "agents.harness_bridge.builds._render_turn_context", Mock(return_value="Act")
    )
    monkeypatch.setattr(
        "agents.harness_bridge.builds._validate_builds_orders",
        Mock(return_value="Illegal order" if failure == "illegal" else None),
    )
    monkeypatch.setattr(
        "agents.harness_bridge.builds._salvage_valid_orders", Mock(return_value=(None, []))
    )
    monkeypatch.setattr("agents.harness_bridge.builds._send_confirmation", Mock())
    monkeypatch.setattr("agents.harness_bridge.builds.write_frames", Mock())
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", Mock())
    event = _event()
    event["requiredCount"] = 1
    event["config"]["timing"]["orderRetryLimit"] = 1
    builds_turn_handler(event, None)

    payloads = [frame["payload"] for call in frames.call_args_list for frame in call.args[1]]
    expected = {
        "malformed": [None, "CONTENT", "CONTENT"],
        "illegal": [None, "CONTENT", "CONTENT"],
        "timeout": [None, "TECHNICAL"],
        "valid_empty": [None, "CONTENT", None],
    }
    assert [payload.get("retryReason") for payload in payloads] == expected[failure]


def test_reused_attempts_are_deduplicated_and_usage_records_not_counted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    telemetry = Mock()
    monkeypatch.setattr("agents.runtime_bridge.attempts.write_frames", telemetry)
    monkeypatch.setattr(
        "agents.runtime_bridge.usage.account_invocation_costs", Mock(return_value=[])
    )
    duplicate = _response("same-call")
    duplicate.model_attempts.extend(duplicate.model_attempts[:])
    duplicate.model_invocations.append(
        RuntimeModelInvocation("usage-only", "same-model", 1, 2, 0, 0, 1)
    )
    runtime = Mock(side_effect=[duplicate, duplicate, duplicate])
    monkeypatch.setattr("agents.harness_bridge.client.invoke_runtime_once", runtime)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", Mock())

    orders_turn_handler(_event(), None)

    frames = [frame for call in telemetry.call_args_list for frame in call.args[1]]
    assert len(frames) == 1
    assert frames[0]["payload"]["invocationId"] == "same-call"


@pytest.mark.parametrize(
    "stage", ["NEGOTIATION", "ORDERS", "RETREATS", "BUILDS", "DIARY", "NARRATOR"]
)
def test_identity_dimensions_are_stable_but_logical_requests_are_distinct(stage: str) -> None:
    @with_model_request_context(stage)
    def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
        return {"id": logical_request_id()}

    event = {**_event(), "round": 1}
    original = handler(event, None)["id"]
    assert handler(deepcopy(event), object())["id"] == original
    for dimension in ("gameId", "power", "gameState"):
        changed = deepcopy(event)
        if dimension == "gameState":
            changed["gameState"]["phase"] = "1901-FALL-MOVEMENT"
        else:
            changed[dimension] += "-other"
        assert handler(changed, None)["id"] != original
    assert (handler({**event, "round": 2}, None)["id"] != original) == (stage == "NEGOTIATION")
    assert logical_request_id() is None


def test_stage_separates_requests() -> None:
    identities = []
    for stage in ("NEGOTIATION", "ORDERS", "RETREATS", "BUILDS", "DIARY", "NARRATOR"):

        @with_model_request_context(stage)
        def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
            return {"id": logical_request_id()}

        identities.append(handler(_event(), None)["id"])
    assert len(set(identities)) == 6


def test_narrator_without_power_has_explicit_identity_and_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    frames = Mock()
    monkeypatch.setattr("agents.runtime_bridge.attempts.write_frames", frames)

    @with_model_request_context("NARRATOR")
    def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
        persist_model_attempts([RuntimeModelAttempt("call", "model")])
        return {}

    event = _event()
    del event["power"]
    handler(event, None)

    payload = frames.call_args.args[1][0]["payload"]
    assert payload["power"] == payload["stage"] == "NARRATOR"
    assert payload["requestId"]


def test_client_callback_and_returned_attempts_emit_one_frame(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agents.runtime_bridge.client import _agentcore_runtime_client

    _agentcore_runtime_client.cache_clear()
    runtime = Mock()
    runtime.invoke_agent_runtime.return_value = {
        "contentType": "application/json",
        "response": [
            json.dumps(
                {
                    "schemaVersion": "1.0",
                    "toolCalls": _orders_call(),
                    "modelInvocations": [],
                    "modelAttempts": [{"invocationId": "call", "modelId": "model"}],
                }
            ).encode()
        ],
    }
    frames = Mock()
    monkeypatch.setattr("agents.runtime_bridge.client._agentcore_runtime_client", lambda _: runtime)
    monkeypatch.setattr("agents.runtime_bridge.attempts.write_frames", frames)
    monkeypatch.setattr("agents.harness_bridge.orders._validate_orders", Mock(return_value=None))
    monkeypatch.setattr("agents.harness_bridge.orders._send_confirmation", Mock())
    monkeypatch.setattr("agents.harness_bridge.orders.write_frames", Mock())

    orders_turn_handler(_event(), None)

    frames.assert_called_once()
    assert len(frames.call_args.args[1]) == 1


def test_telemetry_write_failure_preserves_result_and_spend_accounting(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    response = _response("call", tool_calls=_orders_call())
    usage = RuntimeModelInvocation("usage", "same-model", 1, 2, 0, 0, 1)
    response.model_invocations.append(usage)
    runtime = Mock(return_value=response)
    telemetry = Mock(side_effect=RuntimeError("DynamoDB write failed"))
    account = Mock(return_value=[])
    outcomes = Mock()
    monkeypatch.setattr("agents.harness_bridge.client.invoke_runtime_once", runtime)
    monkeypatch.setattr("agents.runtime_bridge.attempts.write_frames", telemetry)
    monkeypatch.setattr("agents.runtime_bridge.usage.account_invocation_costs", account)
    monkeypatch.setattr("agents.harness_bridge.orders._validate_orders", Mock(return_value=None))
    monkeypatch.setattr("agents.harness_bridge.orders._send_confirmation", Mock())
    monkeypatch.setattr("agents.harness_bridge.orders.write_frames", outcomes)

    result = orders_turn_handler(_event(), None)

    assert result == {
        "power": "FRANCE",
        "orders": [{"type": "HOLD", "location": "PAR"}],
    }
    account.assert_called_once_with("game-123", [usage])
    assert outcomes.call_args.args[1][0]["type"] == "ORDER_SUBMITTED"
    record = next(
        record
        for record in caplog.records
        if record.message.startswith("Model attempt telemetry persistence failed ")
    )
    detail = json.loads(record.message.removeprefix("Model attempt telemetry persistence failed "))
    assert detail["gameId"] == "game-123"
    assert detail["power"] == "FRANCE"
    assert detail["stage"] == "ORDERS"
    assert detail["requestId"]
    assert detail["invocationIds"] == ["call"]


def test_invalid_telemetry_context_does_not_preempt_the_original_handler() -> None:
    core = Mock(return_value={"original": True})
    handler = with_model_request_context("ORDERS")(core)
    event = {"gameState": None}

    assert handler(event, None) == {"original": True}
    core.assert_called_once_with(event, None)
    assert logical_request_id() is None


def test_legacy_response_does_not_invent_attempts() -> None:
    response = _parse_runtime_response(
        json.dumps(
            {
                "schemaVersion": "1.0",
                "toolCalls": [],
                "modelInvocations": [
                    {
                        "invocationId": "usage",
                        "modelId": "model",
                        "inputTokens": 1,
                        "outputTokens": 2,
                        "cacheReadInputTokens": 0,
                        "cacheWriteInputTokens": 0,
                        "latencyMs": 1,
                    }
                ],
            }
        ).encode()
    )
    assert response.model_attempts == []
    assert len(response.model_invocations) == 1


@pytest.mark.parametrize(
    "attempts",
    [None, {}, [None], [{"invocationId": "", "modelId": "model"}], [{"invocationId": "call"}]],
)
def test_attempt_protocol_rejects_invalid_identifiers(attempts: Any) -> None:
    with pytest.raises(TypeError):
        _parse_runtime_response(
            json.dumps(
                {
                    "schemaVersion": "1.0",
                    "toolCalls": [],
                    "modelInvocations": [],
                    "modelAttempts": attempts,
                }
            ).encode()
        )


def test_attempt_protocol_accepts_failed_calls_without_usage() -> None:
    response = _parse_runtime_response(
        json.dumps(
            {
                "schemaVersion": "1.0",
                "toolCalls": [],
                "modelInvocations": [],
                "modelAttempts": [{"invocationId": "failed", "modelId": "model"}],
                "stopReason": "model_unavailable",
            }
        ).encode()
    )
    assert response.model_attempts == [RuntimeModelAttempt("failed", "model")]
    assert response.model_invocations == []


@pytest.mark.parametrize("reason", [None, "CONTENT", "TECHNICAL", "UNKNOWN", "future", {}])
def test_attempt_reason_is_optional_and_unknown_values_are_forward_compatible(reason: Any) -> None:
    response = _parse_runtime_response(
        json.dumps(
            {
                "schemaVersion": "1.0",
                "toolCalls": [],
                "modelInvocations": [],
                "modelAttempts": [
                    {"invocationId": "call", "modelId": "model", "retryReason": reason}
                ],
            }
        ).encode()
    )
    expected = reason if reason in (None, "CONTENT", "TECHNICAL", "UNKNOWN") else "UNKNOWN"
    assert response.model_attempts[0].retry_reason == expected


def test_attempts_are_observed_before_malformed_tool_calls_are_rejected() -> None:
    attempts = Mock()
    with pytest.raises(TypeError, match="toolCalls"):
        _parse_runtime_response(
            json.dumps(
                {
                    "schemaVersion": "1.0",
                    "toolCalls": "malformed",
                    "modelInvocations": [],
                    "modelAttempts": [{"invocationId": "failed", "modelId": "model"}],
                }
            ).encode(),
            on_model_attempts=attempts,
        )
    attempts.assert_called_once_with([RuntimeModelAttempt("failed", "model")])


def test_no_request_context_does_not_invent_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    frames = Mock()
    monkeypatch.setattr("agents.runtime_bridge.attempts.write_frames", frames)
    persist_model_attempts([RuntimeModelAttempt("call", "model")])
    frames.assert_not_called()
