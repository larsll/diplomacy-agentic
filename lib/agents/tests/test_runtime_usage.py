from decimal import Decimal
from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError

from agents.harness_bridge.token_usage import ModelInvocationLog, aggregate_token_usage
from agents.runtime_bridge.client import RuntimeModelInvocation
from agents.runtime_bridge.usage import (
    account_invocation_costs,
    account_turn_cost,
    aggregate_usage,
    compute_cost_usd,
)


def _invocation(**overrides: object) -> RuntimeModelInvocation:
    values: dict[str, object] = {
        "invocation_id": "call-1",
        "model_id": "qwen.qwen3-32b",
        "input_tokens": 1000,
        "output_tokens": 500,
        "cache_read_input_tokens": 100,
        "cache_write_input_tokens": 25,
        "latency_ms": 250,
    }
    values.update(overrides)
    return RuntimeModelInvocation(**values)  # type: ignore[arg-type]


def test_computes_cost_from_measured_usage_with_explicit_cache_fallback() -> None:
    cost, assumptions = compute_cost_usd([_invocation()])

    assert cost == Decimal("0.000595")
    assert assumptions == [
        "qwen.qwen3-32b: cache-read tokens billed at input rate.",
        "qwen.qwen3-32b: cache-write tokens billed at input rate.",
    ]


def test_computes_cost_with_catalogued_cache_prices() -> None:
    cost, assumptions = compute_cost_usd([_invocation(model_id="eu.amazon.nova-pro-v1:0")])

    assert cost == Decimal("0.00307125")
    assert assumptions == []


def test_aggregate_usage_embeds_invocation_detail() -> None:
    usage = aggregate_usage([_invocation()])

    assert usage["inputTokens"] == 1000
    assert usage["outputTokens"] == 500
    assert usage["costUsd"] == 0.000595
    assert usage["invocations"][0]["invocationId"] == "call-1"


def test_token_usage_reports_failed_calls_measured_as_zero() -> None:
    log = ModelInvocationLog([_invocation()])
    log.failed_calls = 0

    usage = aggregate_token_usage(log)

    assert usage is not None
    assert usage["modelCallCount"] == 1
    assert usage["failedCallCount"] == 0


def test_token_usage_omits_failed_calls_when_unmeasured() -> None:
    usage = aggregate_token_usage(ModelInvocationLog([_invocation()]))

    assert usage is not None
    assert "failedCallCount" not in usage


def test_token_usage_for_failed_calls_without_any_completed_call() -> None:
    log = ModelInvocationLog()
    log.failed_calls = 2
    log.model_id = "requested-model"

    assert aggregate_token_usage(log) == {
        "modelCallCount": 0,
        "inputTokens": 0,
        "outputTokens": 0,
        "cacheReadInputTokens": 0,
        "cacheWriteInputTokens": 0,
        "modelId": "requested-model",
        "failedCallCount": 2,
    }


def test_token_usage_is_absent_without_calls_or_failures() -> None:
    assert aggregate_token_usage(None) is None
    assert aggregate_token_usage(ModelInvocationLog()) is None
    empty_measured = ModelInvocationLog()
    empty_measured.failed_calls = 0
    assert aggregate_token_usage(empty_measured) is None


def test_aggregates_all_runtime_calls_into_token_usage_including_cache_tokens() -> None:
    usage = aggregate_token_usage(
        [
            _invocation(),
            _invocation(
                invocation_id="call-2",
                input_tokens=200,
                output_tokens=75,
                cache_read_input_tokens=50,
                cache_write_input_tokens=10,
            ),
        ]
    )

    assert usage == {
        "modelCallCount": 2,
        "inputTokens": 1200,
        "outputTokens": 575,
        "cacheReadInputTokens": 150,
        "cacheWriteInputTokens": 35,
        "modelId": "qwen.qwen3-32b",
    }


def test_unknown_model_has_no_computed_cost() -> None:
    cost, assumptions = compute_cost_usd([_invocation(model_id="unknown-model")])

    assert cost is None
    assert assumptions == ["No complete pricing is configured for unknown-model."]


def test_accounts_each_runtime_invocation_by_its_id(monkeypatch: pytest.MonkeyPatch) -> None:
    dynamodb = Mock()
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setattr("agents.runtime_bridge.usage.boto3.client", Mock(return_value=dynamodb))

    assumptions = account_invocation_costs(
        "game-1", [_invocation(), _invocation(invocation_id="call-2")]
    )

    assert assumptions == [
        "qwen.qwen3-32b: cache-read tokens billed at input rate.",
        "qwen.qwen3-32b: cache-write tokens billed at input rate.",
        "qwen.qwen3-32b: cache-read tokens billed at input rate.",
        "qwen.qwen3-32b: cache-write tokens billed at input rate.",
    ]
    assert dynamodb.transact_write_items.call_count == 2
    first_transaction = dynamodb.transact_write_items.call_args_list[0].kwargs["TransactItems"]
    second_transaction = dynamodb.transact_write_items.call_args_list[1].kwargs["TransactItems"]
    assert first_transaction[0]["Put"]["Item"]["SK"] == {"S": "USAGE#invocation:call-1"}
    assert second_transaction[0]["Put"]["Item"]["SK"] == {"S": "USAGE#invocation:call-2"}


def test_accounts_a_logical_turn_once(monkeypatch: pytest.MonkeyPatch) -> None:
    dynamodb = Mock()
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setattr("agents.runtime_bridge.usage.boto3.client", Mock(return_value=dynamodb))

    assert account_turn_cost("game-1", "turn-1", Decimal("0.123")) is True

    transaction = dynamodb.transact_write_items.call_args.kwargs["TransactItems"]
    assert transaction[0]["Put"]["Item"]["SK"] == {"S": "USAGE#turn-1"}
    assert transaction[1]["Update"]["ExpressionAttributeValues"] == {":cost": {"N": "0.123"}}


def test_duplicate_turn_is_not_accounted_twice(monkeypatch: pytest.MonkeyPatch) -> None:
    dynamodb = Mock()
    dynamodb.transact_write_items.side_effect = ClientError(
        {"Error": {"Code": "TransactionCanceledException", "Message": "duplicate"}},
        "TransactWriteItems",
    )
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setattr("agents.runtime_bridge.usage.boto3.client", Mock(return_value=dynamodb))

    assert account_turn_cost("game-1", "turn-1", Decimal("0.123")) is False
