"""Turn handlers against the real engine, and their failure paths.

The legality gate (``harness_bridge.validation`` and the stage handlers that call it) is the only
thing that enforces "pydip is the sole authority for order legality", so these tests run it
against the real engine handler behind a Lambda-shaped fake rather than a mocked validator. The
same scripted Harness drives the timeout, malformed-output and retry-exhaustion paths of every
stage, including negotiation.
"""

import io
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, cast
from unittest.mock import Mock

import boto3
import pytest
from botocore.exceptions import ClientError, ConnectTimeoutError, ReadTimeoutError

from agents.adapter_types import (
    AgentBusyError,
    BedrockThrottlingError,
    ProviderAuthenticationError,
    ProviderConfigurationError,
    ProviderPolicyViolationError,
)
from agents.harness_bridge import (
    _agentcore_client,
    builds_turn_handler,
    negotiation_turn_handler,
    orders_turn_handler,
    retreats_turn_handler,
    validation,
)
from agents.runtime_bridge.client import RuntimeModelInvocation
from engine.adjudicator import initialize_standard_game, lambda_handler

_Validator = Callable[[Mapping[str, Any], str, Any], str | None]


class _EngineLambda:
    """Mimics ``boto3.client("lambda")`` in front of the real engine handler."""

    def __init__(self) -> None:
        self.invocations: list[dict[str, Any]] = []
        self.kwargs: list[dict[str, Any]] = []

    def invoke(self, **kwargs: Any) -> dict[str, Any]:
        self.kwargs.append(kwargs)
        event = json.loads(kwargs["Payload"])
        self.invocations.append(event)
        try:
            result = lambda_handler(event, None)
        except Exception as error:  # noqa: BLE001 - Lambda reports any handler error this way
            body = {"errorMessage": str(error), "errorType": type(error).__name__}
            return {"FunctionError": "Unhandled", "Payload": io.BytesIO(json.dumps(body).encode())}
        return {"Payload": io.BytesIO(json.dumps(result).encode())}


@pytest.fixture
def engine_lambda(monkeypatch: pytest.MonkeyPatch) -> _EngineLambda:
    fake = _EngineLambda()
    monkeypatch.setenv("ENGINE_FUNCTION_NAME", "engine-fn")
    monkeypatch.setattr(boto3, "client", lambda service: fake)
    return fake


def _movement_state() -> dict[str, Any]:
    return initialize_standard_game()


def _retreat_state() -> dict[str, Any]:
    return {
        **initialize_standard_game(),
        "units": [{"power": "GERMANY", "type": "ARMY", "location": "Burgundy"}],
        "dislodged": [
            {
                "power": "FRANCE",
                "type": "ARMY",
                "location": "Burgundy",
                "retreatOptions": ["Gascony", "Paris"],
            }
        ],
    }


def _build_state() -> dict[str, Any]:
    base = initialize_standard_game()
    return {
        **base,
        "phase": "1901-WINTER-ADJUSTMENT",
        "units": [
            unit
            for unit in cast(list[dict[str, Any]], base["units"])
            if not (unit["power"] == "GERMANY" and unit["location"] == "Berlin")
        ],
    }


_LEGAL_AND_ILLEGAL: list[tuple[str, _Validator, Callable[[], dict[str, Any]], str, Any, Any]] = [
    (
        "validate_orders",
        validation._validate_orders,
        _movement_state,
        "GERMANY",
        [{"type": "MOVE", "location": "Berlin", "destination": "Kiel"}],
        [{"type": "MOVE", "location": "Berlin", "destination": "Moscow"}],
    ),
    (
        "validate_retreat_orders",
        validation._validate_retreat_orders,
        _retreat_state,
        "FRANCE",
        [{"type": "RETREAT", "location": "Burgundy", "destination": "Paris"}],
        [{"type": "RETREAT", "location": "Burgundy", "destination": "Munich"}],
    ),
    (
        "validate_adjustment_orders",
        validation._validate_builds_orders,
        _build_state,
        "GERMANY",
        [{"type": "BUILD", "location": "Berlin", "unitType": "ARMY"}],
        [{"type": "BUILD", "location": "Munich", "unitType": "ARMY"}],
    ),
]
_IDS = ["movement", "retreat", "build"]


@pytest.mark.parametrize(
    ("action", "validator", "make_state", "power", "legal", "illegal"),
    _LEGAL_AND_ILLEGAL,
    ids=_IDS,
)
def test_validator_accepts_a_legal_sheet(
    engine_lambda: _EngineLambda,
    action: str,
    validator: _Validator,
    make_state: Callable[[], dict[str, Any]],
    power: str,
    legal: Any,
    illegal: Any,
) -> None:
    state = make_state()

    assert validator(state, power, legal) is None

    assert engine_lambda.kwargs[0]["FunctionName"] == "engine-fn"
    assert engine_lambda.invocations == [
        {"action": action, "state": state, "power": power, "orders": legal}
    ]


@pytest.mark.parametrize(
    ("action", "validator", "make_state", "power", "legal", "illegal"),
    _LEGAL_AND_ILLEGAL,
    ids=_IDS,
)
def test_validator_returns_the_engines_message_for_an_illegal_sheet(
    engine_lambda: _EngineLambda,
    action: str,
    validator: _Validator,
    make_state: Callable[[], dict[str, Any]],
    power: str,
    legal: Any,
    illegal: Any,
) -> None:
    detail = validator(make_state(), power, illegal)

    assert detail is not None
    assert detail != ""
    assert engine_lambda.invocations[0]["action"] == action
    # The engine's own wording is passed through, not a generic placeholder.
    assert not detail.startswith("Submitted")


@pytest.mark.parametrize(
    ("validator", "fallback"),
    [
        (validation._validate_orders, "Submitted orders are illegal."),
        (validation._validate_retreat_orders, "Submitted retreat orders are illegal."),
        (validation._validate_builds_orders, "Submitted build orders are illegal."),
    ],
    ids=_IDS,
)
def test_validator_falls_back_to_a_generic_message_when_the_error_has_no_message(
    monkeypatch: pytest.MonkeyPatch, validator: _Validator, fallback: str
) -> None:
    class _Silent:
        def invoke(self, **_: Any) -> dict[str, Any]:
            body = {"errorType": "IllegalOrderError", "errorMessage": ""}
            return {"FunctionError": "Unhandled", "Payload": io.BytesIO(json.dumps(body).encode())}

    monkeypatch.setenv("ENGINE_FUNCTION_NAME", "engine-fn")
    monkeypatch.setattr(boto3, "client", lambda service: _Silent())

    assert validator({}, "FRANCE", []) == fallback


@pytest.mark.parametrize(
    "validator",
    [
        validation._validate_orders,
        validation._validate_retreat_orders,
        validation._validate_builds_orders,
    ],
    ids=_IDS,
)
@pytest.mark.parametrize(
    "body",
    [
        {"errorType": "InvalidGameStateError", "errorMessage": "bad state"},
        {"errorType": "Sandbox.Timedout", "errorMessage": "Task timed out after 30 seconds"},
        {},
    ],
)
def test_validator_raises_for_an_engine_failure_that_is_not_an_illegal_order(
    monkeypatch: pytest.MonkeyPatch, validator: _Validator, body: dict[str, str]
) -> None:
    class _Crashing:
        def invoke(self, **_: Any) -> dict[str, Any]:
            return {"FunctionError": "Unhandled", "Payload": io.BytesIO(json.dumps(body).encode())}

    monkeypatch.setenv("ENGINE_FUNCTION_NAME", "engine-fn")
    monkeypatch.setattr(boto3, "client", lambda service: _Crashing())

    with pytest.raises(validation.EngineFailureError):
        validator({}, "FRANCE", [])


def test_partial_validation_returns_per_order_results(engine_lambda: _EngineLambda) -> None:
    orders = [
        {"type": "MOVE", "location": "Berlin", "destination": "Kiel"},
        {"type": "MOVE", "location": "Munich", "destination": "Moscow"},
    ]

    results = validation._validate_partial(
        _movement_state(), "GERMANY", orders, "validate_orders_partial"
    )

    assert [entry["order"] for entry in results] == orders
    assert [entry["error"] is None for entry in results] == [True, False]


def test_partial_validation_is_empty_when_the_engine_reports_a_function_error(
    engine_lambda: _EngineLambda,
) -> None:
    assert validation._validate_partial({}, "GERMANY", [], "no_such_action") == []


def test_partial_validation_is_empty_when_the_engine_call_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _boom(service: str) -> Any:
        raise RuntimeError("lambda unavailable")

    monkeypatch.setenv("ENGINE_FUNCTION_NAME", "engine-fn")
    monkeypatch.setattr(boto3, "client", _boom)

    assert validation._validate_partial({}, "GERMANY", [], "validate_orders_partial") == []


# --- stage handlers against the real engine ----------------------------------------------------

_HARNESS_ARN = "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/power"


def _tool_use_stream(tool_use_id: str, name: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "stream": [
            {
                "contentBlockStart": {
                    "contentBlockIndex": 0,
                    "start": {"toolUse": {"toolUseId": tool_use_id, "name": name}},
                }
            },
            {
                "contentBlockDelta": {
                    "contentBlockIndex": 0,
                    "delta": {"toolUse": {"input": json.dumps(payload)}},
                }
            },
        ]
    }


_submit_count = 0


def _submit(orders: Any, **extra: Any) -> dict[str, Any]:
    global _submit_count
    _submit_count += 1
    return _tool_use_stream(f"submit-{_submit_count}", "submit_orders", {"orders": orders, **extra})


def _confirmation() -> dict[str, Any]:
    return _tool_use_stream("confirm", "diary_entry", {})


def _no_tool_use() -> dict[str, Any]:
    return {
        "stream": [{"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": "I hold."}}}]
    }


def _timeout() -> ReadTimeoutError:
    return ReadTimeoutError(endpoint_url="https://example.test")


class _Harness:
    """A scripted ``invoke_harness``: each call consumes one entry, then confirms."""

    def __init__(self, script: list[Any]) -> None:
        self.script = list(script)
        self.calls: list[dict[str, Any]] = []

    def invoke_harness(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        item = self.script.pop(0) if self.script else _confirmation()
        if isinstance(item, Exception):
            raise item
        return cast(dict[str, Any], item)


@dataclass
class _Rig:
    engine: _EngineLambda
    frames: Mock
    harness: _Harness = field(default_factory=lambda: _Harness([]))

    def written(self) -> list[dict[str, Any]]:
        return [frame for call in self.frames.call_args_list for frame in call.args[1]]


@pytest.fixture
def rig(engine_lambda: _EngineLambda, monkeypatch: pytest.MonkeyPatch) -> _Rig:
    _agentcore_client.cache_clear()
    state = _Rig(engine=engine_lambda, frames=Mock())

    def _client(service: str, *args: Any, **kwargs: Any) -> Any:
        return engine_lambda if service == "lambda" else state.harness

    monkeypatch.setattr(boto3, "client", _client)
    for module in ("orders", "retreats", "builds", "negotiation", "validation", "degrade"):
        monkeypatch.setattr(f"agents.harness_bridge.{module}.write_frames", state.frames)
    return state


@dataclass(frozen=True)
class _Stage:
    name: str
    handler: Callable[[dict[str, Any], Any], dict[str, Any]]
    power: str
    state: Callable[[], dict[str, Any]]
    legal: list[dict[str, Any]]
    illegal: list[dict[str, Any]]
    fallback: str
    label: str
    event_extra: dict[str, Any] = field(default_factory=dict)
    # Harness answers after a final illegal sheet that has nothing salvageable. The builds stage
    # re-asks the agent to confirm the forfeiture, and here the agent re-submits the illegal sheet.
    after_illegal: tuple[Any, ...] = ()
    timeout_calls: int = 1

    def event(self, retry_limit: int) -> dict[str, Any]:
        return {
            "harnessArn": _HARNESS_ARN,
            "gameId": "game-123",
            "power": self.power,
            "gameState": self.state(),
            "config": {"timing": {"orderRetryLimit": retry_limit, "modelCallTimeoutSeconds": 90}},
            **self.event_extra,
        }


_STAGES = [
    _Stage(
        name="orders",
        handler=orders_turn_handler,
        power="GERMANY",
        state=_movement_state,
        legal=[{"type": "MOVE", "location": "Berlin", "destination": "Kiel"}],
        illegal=[{"type": "MOVE", "location": "Berlin", "destination": "Moscow"}],
        fallback="HOLD",
        label="ORDERS",
    ),
    _Stage(
        name="retreats",
        handler=retreats_turn_handler,
        power="FRANCE",
        state=lambda: {**_retreat_state(), "phase": "1901-FALL-RETREAT"},
        legal=[{"type": "RETREAT", "location": "Burgundy", "destination": "Paris"}],
        illegal=[{"type": "RETREAT", "location": "Burgundy", "destination": "Munich"}],
        fallback="DISBAND",
        label="RETREATS",
    ),
    _Stage(
        name="builds",
        handler=builds_turn_handler,
        power="GERMANY",
        state=_build_state,
        legal=[{"type": "BUILD", "location": "Berlin", "unitType": "ARMY"}],
        illegal=[{"type": "BUILD", "location": "Munich", "unitType": "ARMY"}],
        fallback="SKIP",
        label="BUILDS",
        event_extra={
            "requiredCount": 1,
            "availableBuildLocations": [{"territory": "Berlin", "army": "Berlin"}],
        },
        after_illegal=(_submit([{"type": "BUILD", "location": "Munich", "unitType": "ARMY"}]),),
        timeout_calls=2,
    ),
]
_STAGE_PARAMS = [pytest.param(stage, id=stage.name) for stage in _STAGES]


def _tool_result(call: dict[str, Any]) -> dict[str, Any]:
    return cast(dict[str, Any], call["messages"][-1]["content"][0]["toolResult"])


@pytest.mark.parametrize("stage", _STAGE_PARAMS)
def test_a_legal_sheet_is_accepted_by_the_real_engine(stage: _Stage, rig: _Rig) -> None:
    rig.harness = _Harness([_submit(stage.legal)])

    result = stage.handler(stage.event(retry_limit=1), None)

    assert result == {"power": stage.power, "orders": stage.legal}
    assert [frame["type"] for frame in rig.written()] == ["ORDER_SUBMITTED"]
    assert rig.written()[0]["payload"]["orders"] == stage.legal
    assert len(rig.harness.calls) == 2
    assert _tool_result(rig.harness.calls[1])["status"] == "success"


@pytest.mark.parametrize("stage", _STAGE_PARAMS)
def test_an_illegal_sheet_is_sent_back_with_the_engines_reason_and_then_accepted(
    stage: _Stage, rig: _Rig
) -> None:
    rig.harness = _Harness([_submit(stage.illegal), _submit(stage.legal)])
    expected_reason = {
        "orders": validation._validate_orders,
        "retreats": validation._validate_retreat_orders,
        "builds": validation._validate_builds_orders,
    }[stage.name](stage.state(), stage.power, stage.illegal)

    result = stage.handler(stage.event(retry_limit=1), None)

    assert result == {"power": stage.power, "orders": stage.legal}
    correction = _tool_result(rig.harness.calls[1])
    assert correction["status"] == "error"
    assert expected_reason is not None
    assert expected_reason in correction["content"][0]["text"]
    assert [frame["type"] for frame in rig.written()] == ["ORDER_SUBMITTED"]


@pytest.mark.parametrize("stage", _STAGE_PARAMS)
def test_a_sheet_that_stays_illegal_degrades_with_the_engines_rejection(
    stage: _Stage, rig: _Rig
) -> None:
    # With one retry the second illegal sheet is the final one; its salvage attempt finds nothing
    # legal and closes the tool call with an error confirmation.
    rig.harness = _Harness(
        [_submit(stage.illegal), _submit(stage.illegal), _confirmation(), *stage.after_illegal]
    )

    result = stage.handler(stage.event(retry_limit=1), None)

    assert result == {"power": stage.power, "orders": []}
    (frame,) = rig.written()
    assert frame["type"] == "DEGRADED_EVENT"
    payload = frame["payload"]
    assert (payload["reason"], payload["fallback"], payload["stage"]) == (
        "ILLEGAL_ORDER",
        stage.fallback,
        stage.label,
    )
    (rejected,) = payload["rejected"]
    assert rejected["order"] == stage.illegal[0]
    assert rejected["attributedTo"] == "AGENT"
    assert rejected["outcome"] == "INVALID"
    assert rejected["reason"]
    assert payload["detail"]


@pytest.mark.parametrize("stage", _STAGE_PARAMS)
def test_a_model_timeout_degrades_without_retrying(stage: _Stage, rig: _Rig) -> None:
    rig.harness = _Harness([_timeout(), _timeout(), _timeout()])

    result = stage.handler(stage.event(retry_limit=2), None)

    assert result == {"power": stage.power, "orders": []}
    assert len(rig.harness.calls) == stage.timeout_calls
    (frame,) = rig.written()
    assert frame["payload"]["reason"] == "TIMEOUT"
    assert frame["payload"]["detail"] == "The model did not answer within the 90s call limit."
    assert frame["payload"]["fallback"] == stage.fallback


@pytest.mark.parametrize("stage", _STAGE_PARAMS)
def test_malformed_output_is_corrected_in_session_and_then_accepted(
    stage: _Stage, rig: _Rig
) -> None:
    rig.harness = _Harness([_no_tool_use(), _submit(stage.legal)])

    result = stage.handler(stage.event(retry_limit=1), None)

    assert result == {"power": stage.power, "orders": stage.legal}
    correction = rig.harness.calls[1]["messages"]
    assert [message["role"] for message in correction] == ["user"]
    assert "invoke the tool directly" in correction[0]["content"][0]["text"]
    assert [frame["type"] for frame in rig.written()] == ["ORDER_SUBMITTED"]


@pytest.mark.parametrize("stage", _STAGE_PARAMS)
def test_malformed_output_that_persists_degrades(stage: _Stage, rig: _Rig) -> None:
    rig.harness = _Harness([_no_tool_use(), _no_tool_use(), _no_tool_use()])

    result = stage.handler(stage.event(retry_limit=1), None)

    assert result == {"power": stage.power, "orders": []}
    (frame,) = rig.written()
    assert frame["payload"]["reason"] == "MALFORMED_OUTPUT"
    assert frame["payload"]["fallback"] == stage.fallback
    assert frame["payload"]["stage"] == stage.label


@pytest.mark.parametrize("stage", _STAGE_PARAMS)
def test_orders_fixed_is_used_when_the_primary_sheet_is_illegal(stage: _Stage, rig: _Rig) -> None:
    rig.harness = _Harness([_submit(stage.illegal, orders_fixed=stage.legal)])

    result = stage.handler(stage.event(retry_limit=1), None)

    assert result == {"power": stage.power, "orders": stage.legal}
    assert len(rig.harness.calls) == 2
    assert _tool_result(rig.harness.calls[1])["status"] == "success"
    assert [frame["type"] for frame in rig.written()] == ["ORDER_SUBMITTED"]


@pytest.mark.parametrize("stage", _STAGE_PARAMS)
def test_orders_fixed_does_not_rescue_a_sheet_that_is_also_illegal(
    stage: _Stage, rig: _Rig
) -> None:
    rig.harness = _Harness(
        [_submit(stage.illegal, orders_fixed=stage.illegal), _submit(stage.legal)]
    )

    result = stage.handler(stage.event(retry_limit=1), None)

    assert result == {"power": stage.power, "orders": stage.legal}
    assert _tool_result(rig.harness.calls[1])["status"] == "error"


@pytest.mark.parametrize("stage", _STAGE_PARAMS)
@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (AgentBusyError("busy"), "AGENT_BUSY"),
        (ProviderConfigurationError("not configured"), "PROVIDER_NOT_CONFIGURED"),
        (ProviderAuthenticationError("bad key"), "PROVIDER_AUTH_FAILED"),
        (ProviderPolicyViolationError("policy"), "PROVIDER_POLICY_VIOLATION"),
        (KeyError("orders"), "UNEXPECTED_ERROR"),
    ],
    ids=["busy", "not-configured", "auth", "policy", "unexpected"],
)
def test_the_safety_net_maps_errors_to_a_reason_coded_degrade(
    stage: _Stage,
    error: Exception,
    reason: str,
    rig: _Rig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(f"agents.harness_bridge.{stage.name}._invoke_once", Mock(side_effect=error))

    result = stage.handler(stage.event(retry_limit=0), None)

    assert result == {"power": stage.power, "orders": []}
    (frame,) = rig.written()
    assert frame["payload"]["reason"] == reason
    assert frame["payload"]["fallback"] == stage.fallback
    assert frame["payload"]["stage"] == stage.label


@pytest.mark.parametrize("stage", _STAGE_PARAMS)
def test_an_unexpected_error_degrade_keeps_the_tokens_already_spent(
    stage: _Stage, rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _spend_then_fail(**kwargs: Any) -> Any:
        kwargs["model_invocations"].append(
            RuntimeModelInvocation("call-1", "model-1", 100, 20, 0, 0, 1)
        )
        raise KeyError("unexpected")

    monkeypatch.setattr(
        f"agents.harness_bridge.{stage.name}._invoke_once", Mock(side_effect=_spend_then_fail)
    )

    stage.handler(stage.event(retry_limit=0), None)

    (frame,) = rig.written()
    assert frame["payload"]["reason"] == "UNEXPECTED_ERROR"
    assert frame["payload"]["tokenUsage"]["inputTokens"] == 100


@pytest.mark.parametrize("stage", _STAGE_PARAMS)
def test_the_safety_net_lets_throttling_reach_step_functions(
    stage: _Stage, rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        f"agents.harness_bridge.{stage.name}._invoke_once",
        Mock(side_effect=BedrockThrottlingError("ThrottlingException")),
    )

    with pytest.raises(BedrockThrottlingError):
        stage.handler(stage.event(retry_limit=0), None)

    rig.frames.assert_not_called()


@pytest.mark.parametrize("stage", _STAGE_PARAMS)
def test_a_throttled_call_is_retried_in_process_and_counted_as_failed(
    stage: _Stage, rig: _Rig, throttling_sleep: Mock
) -> None:
    throttled = ClientError({"Error": {"Code": "ThrottlingException"}}, "InvokeHarness")
    rig.harness = _Harness([throttled, throttled, _submit(stage.legal)])

    result = stage.handler(stage.event(retry_limit=1), None)

    assert result == {"power": stage.power, "orders": stage.legal}
    assert [call.args[0] for call in throttling_sleep.call_args_list] == [2.0, 4.0]
    (frame,) = rig.written()
    assert frame["type"] == "ORDER_SUBMITTED"
    assert frame["payload"]["tokenUsage"]["failedCallCount"] == 2


@pytest.mark.parametrize("stage", _STAGE_PARAMS)
def test_throttling_retries_are_budgeted_per_turn(
    stage: _Stage, rig: _Rig, throttling_sleep: Mock
) -> None:
    throttled = ClientError({"Error": {"Code": "ThrottlingException"}}, "InvokeHarness")
    rig.harness = _Harness([throttled] * 5)

    with pytest.raises(BedrockThrottlingError):
        stage.handler(stage.event(retry_limit=1), None)

    assert len(rig.harness.calls) == 5
    assert [call.args[0] for call in throttling_sleep.call_args_list] == [2.0, 4.0, 8.0, 16.0]
    rig.frames.assert_not_called()


@pytest.mark.parametrize("stage", _STAGE_PARAMS)
@pytest.mark.parametrize(
    "error",
    [
        BedrockThrottlingError("ThrottlingException"),
        ProviderConfigurationError("not configured"),
        ConnectTimeoutError(endpoint_url="https://example.test"),
        KeyError("unexpected"),
    ],
    ids=["throttled", "provider-stop", "connection", "unexpected"],
)
def test_a_failed_confirmation_call_never_discards_a_validated_sheet(
    stage: _Stage, error: Exception, rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.harness = _Harness([_submit(stage.legal)])
    monkeypatch.setattr("agents.harness_bridge.messages._invoke_once", Mock(side_effect=error))

    result = stage.handler(stage.event(retry_limit=1), None)

    assert result == {"power": stage.power, "orders": stage.legal}
    assert [frame["type"] for frame in rig.written()] == ["ORDER_SUBMITTED"]


# --- negotiation failure paths -----------------------------------------------------------------


def _negotiation_event(max_messages: int = 3) -> dict[str, Any]:
    return {
        "harnessArn": _HARNESS_ARN,
        "gameId": "game-123",
        "power": "GERMANY",
        "round": 2,
        "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
        "config": {
            "timing": {"maxMessagesPerAgentPerRound": max_messages, "modelCallTimeoutSeconds": 90}
        },
    }


@pytest.fixture
def negotiation_rig(rig: _Rig, monkeypatch: pytest.MonkeyPatch) -> _Rig:
    monkeypatch.setattr("agents.harness_bridge.negotiation.load_inbox", Mock(return_value=[]))
    return rig


def _send_messages(count: int, recipient: str = "FRANCE") -> dict[str, Any]:
    return _tool_use_stream(
        f"send-{count}",
        "send_messages",
        {"messages": [{"to": recipient, "body": f"note {i}"} for i in range(count)]},
    )


def test_negotiation_timeout_degrades_to_skip_without_retrying(negotiation_rig: _Rig) -> None:
    negotiation_rig.harness = _Harness([_timeout(), _timeout(), _timeout()])

    result = negotiation_turn_handler(_negotiation_event(), None)

    assert result == {"written": 0, "ready": False}
    assert len(negotiation_rig.harness.calls) == 1
    (frame,) = negotiation_rig.written()
    assert frame["type"] == "DEGRADED_EVENT"
    assert frame["payload"]["reason"] == "TIMEOUT"
    assert frame["payload"]["detail"] == "The model did not answer within the 90s call limit."
    assert frame["payload"]["fallback"] == "SKIP"
    assert frame["payload"]["round"] == 2


def test_negotiation_malformed_output_is_corrected_then_accepted(negotiation_rig: _Rig) -> None:
    negotiation_rig.harness = _Harness(
        [_no_tool_use(), _tool_use_stream("end", "end_negotiation", {})]
    )

    result = negotiation_turn_handler(_negotiation_event(), None)

    assert result == {"written": 0, "ready": True}
    correction = negotiation_rig.harness.calls[1]["messages"]
    assert "invoke the tool directly" in correction[0]["content"][0]["text"]
    assert [frame["type"] for frame in negotiation_rig.written()] == ["NEGOTIATION_READY"]


def test_negotiation_malformed_output_degrades_after_three_attempts(
    negotiation_rig: _Rig,
) -> None:
    negotiation_rig.harness = _Harness([_no_tool_use(), _no_tool_use(), _no_tool_use()])

    result = negotiation_turn_handler(_negotiation_event(), None)

    assert result == {"written": 0, "ready": False}
    assert len(negotiation_rig.harness.calls) == 3
    (frame,) = negotiation_rig.written()
    assert frame["payload"]["reason"] == "MALFORMED_OUTPUT"
    assert frame["payload"]["round"] == 2


def test_negotiation_tool_calls_that_stay_invalid_degrade_with_the_validation_errors(
    negotiation_rig: _Rig,
) -> None:
    invalid = _send_messages(1, recipient="NARNIA")
    negotiation_rig.harness = _Harness([invalid, invalid, invalid])

    result = negotiation_turn_handler(_negotiation_event(), None)

    assert result == {"written": 0, "ready": False}
    assert len(negotiation_rig.harness.calls) == 3
    for call in negotiation_rig.harness.calls[1:]:
        assert _tool_result(call)["status"] == "error"
    (frame,) = negotiation_rig.written()
    assert frame["payload"]["reason"] == "MALFORMED_OUTPUT"
    assert "invalid recipient" in frame["payload"]["detail"]


def test_negotiation_sending_more_than_the_round_cap_is_corrected(negotiation_rig: _Rig) -> None:
    negotiation_rig.harness = _Harness([_send_messages(3), _send_messages(2)])

    result = negotiation_turn_handler(_negotiation_event(max_messages=2), None)

    assert result == {"written": 2, "ready": False}
    correction = _tool_result(negotiation_rig.harness.calls[1])
    assert correction["status"] == "error"
    assert "only 2 remain" in correction["content"][0]["text"]
    assert [frame["type"] for frame in negotiation_rig.written()] == ["MESSAGE", "MESSAGE"]


def test_negotiation_sending_exactly_the_round_cap_is_accepted(negotiation_rig: _Rig) -> None:
    negotiation_rig.harness = _Harness([_send_messages(2)])

    result = negotiation_turn_handler(_negotiation_event(max_messages=2), None)

    assert result == {"written": 2, "ready": False}
    assert len(negotiation_rig.harness.calls) == 2


def _disband_event(retry_limit: int) -> dict[str, Any]:
    state = _build_state()
    # An extra French army puts France one unit over its three supply centers.
    state["units"] = [
        *[unit for unit in state["units"] if unit["power"] != "FRANCE"],
        {"power": "FRANCE", "type": "ARMY", "location": "Paris"},
        {"power": "FRANCE", "type": "ARMY", "location": "Marseilles"},
        {"power": "FRANCE", "type": "FLEET", "location": "Brest Coast"},
        {"power": "FRANCE", "type": "ARMY", "location": "Burgundy"},
    ]
    return {
        "harnessArn": _HARNESS_ARN,
        "gameId": "game-123",
        "power": "FRANCE",
        "gameState": state,
        "requiredCount": -1,
        "availableBuildLocations": [],
        "config": {"timing": {"orderRetryLimit": retry_limit, "modelCallTimeoutSeconds": 90}},
    }


def test_an_empty_disband_sheet_is_sent_back_and_then_accepted(rig: _Rig) -> None:
    disband = [{"type": "DISBAND", "location": "Burgundy"}]
    rig.harness = _Harness([_submit([]), _submit(disband)])

    result = builds_turn_handler(_disband_event(retry_limit=1), None)

    assert result == {"power": "FRANCE", "orders": disband}
    correction = _tool_result(rig.harness.calls[1])
    assert correction["status"] == "error"
    assert "must disband 1 unit" in correction["content"][0]["text"]
    assert [frame["type"] for frame in rig.written()] == ["ORDER_SUBMITTED"]


def test_a_disband_sheet_that_stays_empty_degrades_as_disband(rig: _Rig) -> None:
    rig.harness = _Harness([_submit([]), _confirmation()])

    result = builds_turn_handler(_disband_event(retry_limit=0), None)

    assert result == {"power": "FRANCE", "orders": []}
    (frame,) = rig.written()
    payload = frame["payload"]
    assert (payload["reason"], payload["fallback"], payload["stage"]) == (
        "ILLEGAL_ORDER",
        "DISBAND",
        "BUILDS",
    )
    assert "must disband 1 unit" in payload["detail"]


def test_a_disband_turn_that_fails_unexpectedly_degrades_as_disband(rig: _Rig) -> None:
    rig.harness = _Harness([_timeout()])

    builds_turn_handler(_disband_event(retry_limit=0), None)

    (frame,) = rig.written()
    assert (frame["payload"]["reason"], frame["payload"]["fallback"]) == ("TIMEOUT", "DISBAND")


_BUILDS_STAGE = _STAGES[2]
_CONFIRM_FORFEIT: dict[str, Callable[[], list[Any]]] = {
    "timeout": lambda: [_timeout(), _submit([]), _confirmation()],
    "no_tool_use": lambda: [_no_tool_use(), _no_tool_use(), _submit([]), _confirmation()],
    "no_submit_orders": lambda: [
        _tool_use_stream("diary", "diary_entry", {}),
        _tool_use_stream("diary", "diary_entry", {}),
        _submit([]),
        _confirmation(),
    ],
    "illegal_sheet": lambda: [
        _submit(_BUILDS_STAGE.illegal),
        _submit(_BUILDS_STAGE.illegal),
        _confirmation(),
        _submit([]),
        _confirmation(),
    ],
}


@pytest.mark.parametrize("path", list(_CONFIRM_FORFEIT))
def test_a_confirmed_forfeit_after_a_failed_attempt_is_a_clean_empty_submission(
    path: str, rig: _Rig
) -> None:
    rig.harness = _Harness(_CONFIRM_FORFEIT[path]())

    result = builds_turn_handler(_BUILDS_STAGE.event(retry_limit=1), None)

    assert result == {"power": "GERMANY", "orders": []}
    (frame,) = rig.written()
    assert frame["type"] == "ORDER_SUBMITTED"
    assert frame["payload"]["orders"] == []
