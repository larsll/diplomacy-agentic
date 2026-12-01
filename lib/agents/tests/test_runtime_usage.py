import json
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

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


@mock_aws
def test_duplicate_turn_is_accounted_exactly_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AWS_DEFAULT_REGION", "eu-central-1")
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    games = boto3.resource("dynamodb", region_name="eu-central-1").create_table(
        TableName="games",
        KeySchema=[
            {"AttributeName": "PK", "KeyType": "HASH"},
            {"AttributeName": "SK", "KeyType": "RANGE"},
        ],
        AttributeDefinitions=[
            {"AttributeName": "PK", "AttributeType": "S"},
            {"AttributeName": "SK", "AttributeType": "S"},
        ],
        BillingMode="PAY_PER_REQUEST",
    )
    games.put_item(Item={"PK": "GAME#game-1", "SK": "META", "totalSpendUsd": Decimal("1")})

    assert account_turn_cost("game-1", "turn-1", Decimal("0.123")) is True
    assert account_turn_cost("game-1", "turn-1", Decimal("0.123")) is False
    assert account_turn_cost("game-1", "turn-2", Decimal("0.5")) is True

    meta = games.get_item(Key={"PK": "GAME#game-1", "SK": "META"})["Item"]
    assert meta["totalSpendUsd"] == Decimal("1.623")
    turn = games.get_item(Key={"PK": "GAME#game-1", "SK": "USAGE#turn-1"})["Item"]
    assert turn["costUsd"] == Decimal("0.123")


def test_unexpected_dynamodb_errors_are_not_swallowed(monkeypatch: pytest.MonkeyPatch) -> None:
    dynamodb = Mock()
    dynamodb.transact_write_items.side_effect = ClientError(
        {"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "slow down"}},
        "TransactWriteItems",
    )
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setattr("agents.runtime_bridge.usage.boto3.client", Mock(return_value=dynamodb))

    with pytest.raises(ClientError):
        account_turn_cost("game-1", "turn-1", Decimal("0.123"))


def _cancelled(*reasons: str) -> ClientError:
    return ClientError(
        {
            "Error": {"Code": "TransactionCanceledException", "Message": "cancelled"},
            "CancellationReasons": [{"Code": reason} for reason in reasons],
        },
        "TransactWriteItems",
    )


@pytest.fixture
def dynamodb(monkeypatch: pytest.MonkeyPatch) -> Mock:
    client = Mock()
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setattr("agents.runtime_bridge.usage.boto3.client", Mock(return_value=client))
    monkeypatch.setattr("agents.runtime_bridge.usage.time.sleep", Mock())
    return client


def test_only_a_failed_idempotency_check_means_already_accounted(dynamodb: Mock) -> None:
    dynamodb.transact_write_items.side_effect = _cancelled("ConditionalCheckFailed", "None")

    assert account_turn_cost("game-1", "turn-1", Decimal("0.123")) is False
    assert dynamodb.transact_write_items.call_count == 1


def test_a_transaction_conflict_is_retried_until_the_cost_is_recorded(dynamodb: Mock) -> None:
    dynamodb.transact_write_items.side_effect = [
        _cancelled("None", "TransactionConflict"),
        _cancelled("TransactionConflict", "None"),
        {},
    ]

    assert account_turn_cost("game-1", "turn-1", Decimal("0.123")) is True
    assert dynamodb.transact_write_items.call_count == 3


def test_a_persistent_transaction_conflict_is_raised_not_dropped(dynamodb: Mock) -> None:
    dynamodb.transact_write_items.side_effect = _cancelled("None", "TransactionConflict")

    with pytest.raises(ClientError):
        account_turn_cost("game-1", "turn-1", Decimal("0.123"))
    assert dynamodb.transact_write_items.call_count == 5


@pytest.mark.parametrize("reasons", [("None", "ValidationError"), ()])
def test_other_cancellations_are_raised_immediately(
    dynamodb: Mock, reasons: tuple[str, ...]
) -> None:
    dynamodb.transact_write_items.side_effect = _cancelled(*reasons)

    with pytest.raises(ClientError):
        account_turn_cost("game-1", "turn-1", Decimal("0.123"))
    assert dynamodb.transact_write_items.call_count == 1


def test_a_failed_accounting_is_logged_and_does_not_stop_the_other_calls(
    dynamodb: Mock, caplog: pytest.LogCaptureFixture
) -> None:
    dynamodb.transact_write_items.side_effect = [
        _cancelled("None", "ValidationError"),
        {},
    ]

    account_invocation_costs("game-1", [_invocation(), _invocation(invocation_id="call-2")])

    assert dynamodb.transact_write_items.call_count == 2
    assert "cost not recorded" in caplog.text
    assert "invocation=call-1" in caplog.text


def _write_catalog(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, entries: list[dict[str, object]]
) -> None:
    path = tmp_path / "model-catalog.json"
    path.write_text(json.dumps(entries), encoding="utf-8")
    monkeypatch.setattr("agents.runtime_bridge.usage._CATALOG_PATH", path)


_COLLIDING_CATALOG: list[dict[str, object]] = [
    {
        "provider": "bedrock-mantle",
        "modelId": "shared",
        "apiFormat": "responses",
        "inputPricePer1k": 0.001,
        "outputPricePer1k": 0.002,
    },
    {
        "provider": "ollama-cloud",
        "modelId": "shared",
        "apiFormat": "responses",
        "inputPricePer1k": 0.010,
        "outputPricePer1k": 0.020,
        "cacheReadPricePer1k": 0.005,
    },
    {
        "provider": "ollama-cloud",
        "modelId": "pro",
        "apiFormat": "responses",
        "billing": "subscription",
    },
]


def test_colliding_model_ids_are_priced_by_their_provider(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _write_catalog(monkeypatch, tmp_path, _COLLIDING_CATALOG)
    usage = {"model_id": "shared", "cache_read_input_tokens": 0, "cache_write_input_tokens": 0}

    mantle, _ = compute_cost_usd([_invocation(provider="bedrock-mantle", **usage)])
    ollama, _ = compute_cost_usd([_invocation(provider="ollama-cloud", **usage)])

    assert mantle == Decimal("0.002")
    assert ollama == Decimal("0.020")


def test_cache_read_tokens_use_the_providers_cache_price(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _write_catalog(monkeypatch, tmp_path, _COLLIDING_CATALOG)

    cost, assumptions = compute_cost_usd(
        [
            _invocation(
                provider="ollama-cloud",
                model_id="shared",
                input_tokens=1000,
                output_tokens=0,
                cache_read_input_tokens=400,
                cache_write_input_tokens=0,
            )
        ]
    )

    assert cost == Decimal("0.008")
    assert assumptions == []


def test_a_bare_model_id_that_collides_has_no_cost_instead_of_a_guess(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _write_catalog(monkeypatch, tmp_path, _COLLIDING_CATALOG)

    cost, assumptions = compute_cost_usd([_invocation(model_id="shared")])

    assert cost is None
    assert assumptions == ["No complete pricing is configured for shared."]


def test_legacy_provider_less_usage_resolves_an_unambiguous_model_id(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _write_catalog(monkeypatch, tmp_path, _COLLIDING_CATALOG[:1])

    cost, _ = compute_cost_usd(
        [_invocation(model_id="shared", cache_read_input_tokens=0, cache_write_input_tokens=0)]
    )

    assert cost == Decimal("0.002")


def test_subscription_models_have_unknown_cost_not_zero(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _write_catalog(monkeypatch, tmp_path, _COLLIDING_CATALOG)

    cost, assumptions = compute_cost_usd([_invocation(provider="ollama-cloud", model_id="pro")])

    assert cost is None
    assert assumptions == ["ollama-cloud/pro is subscription-billed; its USD cost is not measured."]


def test_unpriced_provider_model_has_unknown_cost_not_zero(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _write_catalog(monkeypatch, tmp_path, _COLLIDING_CATALOG)

    cost, _ = compute_cost_usd([_invocation(provider="huggingface", model_id="org/m:together")])

    assert cost is None


def test_aggregate_usage_records_the_provider_when_known() -> None:
    usage = aggregate_usage([_invocation(provider="ollama-cloud")])

    assert usage["invocations"][0]["provider"] == "ollama-cloud"
    assert "provider" not in aggregate_usage([_invocation()])["invocations"][0]


def test_each_invocation_is_accounted_once_by_id_across_providers(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _write_catalog(monkeypatch, tmp_path, _COLLIDING_CATALOG)
    dynamodb = Mock()
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setattr("agents.runtime_bridge.usage.boto3.client", Mock(return_value=dynamodb))

    account_invocation_costs(
        "game-1",
        [
            _invocation(invocation_id="a", provider="bedrock-mantle", model_id="shared"),
            _invocation(invocation_id="b", provider="ollama-cloud", model_id="shared"),
        ],
    )

    sort_keys = [
        call.kwargs["TransactItems"][0]["Put"]["Item"]["SK"]["S"]
        for call in dynamodb.transact_write_items.call_args_list
    ]
    assert sort_keys == ["USAGE#invocation:a", "USAGE#invocation:b"]
