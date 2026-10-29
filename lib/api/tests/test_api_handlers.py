import json
from decimal import Decimal
from typing import Any
from unittest.mock import Mock, patch

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

from api.create_game import _budget_warning, _estimate_cost, lambda_handler
from config.catalog import load_catalog
from config.game_config import merge_game_config


@mock_aws
def test_create_game_persists_resolved_config_then_starts_execution(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    table = dynamodb.create_table(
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
    default_config = merge_game_config()
    default_config["promptVersion"] = "ssm-v1"
    boto3.client("ssm", region_name="eu-central-1").put_parameter(
        Name="/ai-diplomacy/dev/default-game-config",
        Value=json.dumps(default_config),
        Type="String",
    )
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv(
        "STATE_MACHINE_ARN", "arn:aws:states:eu-central-1:111111111111:stateMachine:stub"
    )
    monkeypatch.setenv(
        "DEFAULT_GAME_CONFIG_PARAMETER_NAME", "/ai-diplomacy/dev/default-game-config"
    )
    execution_client = Mock()
    boto3_client = boto3.client

    def client(service_name: str, *args: Any, **kwargs: Any) -> Any:
        if service_name == "stepfunctions":
            return execution_client
        return boto3_client(service_name, *args, **kwargs)

    with patch("api.create_game.boto3.client", side_effect=client):
        response = lambda_handler(
            {
                "body": json.dumps({"timing": {"maxNegotiationRounds": 1}}),
                "requestContext": {
                    "authorizer": {
                        "claims": {"sub": "user-123", "cognito:groups": ["GameCreators"]}
                    }
                },
            },
            None,
        )

    response_body = json.loads(response["body"])
    stored_game = table.get_item(Key={"PK": f"GAME#{response_body['gameId']}", "SK": "META"})[
        "Item"
    ]
    assert response["statusCode"] == 201
    assert stored_game["createdBy"] == "user-123"
    assert stored_game["resolvedConfig"]["timing"]["maxNegotiationRounds"] == 1
    assert stored_game["resolvedConfig"]["timing"]["orderRetryLimit"] == 2
    assert stored_game["resolvedConfig"]["promptVersion"] == "ssm-v1"
    assert stored_game["resolvedConfig"]["budget"]["maxSpendUsd"] == Decimal("5.0")
    execution_client.start_execution.assert_called_once()
    start = execution_client.start_execution.call_args.kwargs
    assert start["stateMachineArn"] == "arn:aws:states:eu-central-1:111111111111:stateMachine:stub"
    # The execution name is the game ID: the read handlers rebuild the execution ARN from it.
    assert start["name"] == response_body["gameId"]
    assert json.loads(start["input"]) == {
        "gameId": response_body["gameId"],
        "config": json.loads(json.dumps(stored_game["resolvedConfig"], default=float)),
    }
    assert stored_game["status"] == "RUNNING"
    assert stored_game["recordType"] == "GAME"
    assert response_body["status"] == "RUNNING"
    assert response_body["costEstimateUsd"]["minimum"] > 0
    assert response_body["costEstimateUsd"]["maximum"] > response_body["costEstimateUsd"]["minimum"]
    # The measured estimate for the default six-turn roster exceeds the default $5 budget.
    assert response_body["warning"] == "The configured budget is below the estimated game cost."


def _creator_event(body: object) -> dict[str, Any]:
    return {
        "body": body if isinstance(body, str) else json.dumps(body),
        "requestContext": {
            "authorizer": {"claims": {"sub": "user-123", "cognito:groups": ["GameCreators"]}}
        },
    }


def test_create_game_rejects_invalid_config_without_starting_execution(monkeypatch: Any) -> None:
    monkeypatch.setenv("GAMES_TABLE_NAME", "unused")
    monkeypatch.setenv("STATE_MACHINE_ARN", "unused")

    with (
        patch("api.create_game._load_default_config", return_value=merge_game_config()),
        patch("api.create_game.boto3") as boto,
    ):
        response = lambda_handler(_creator_event({"budget": {"maxSpendUsd": 0}}), None)

    assert response["statusCode"] == 400
    assert "minimum of 0" in json.loads(response["body"])["message"]
    boto.resource.assert_not_called()
    boto.client.assert_not_called()


def test_create_game_rejects_malformed_json_without_starting_execution(monkeypatch: Any) -> None:
    monkeypatch.setenv("GAMES_TABLE_NAME", "unused")
    monkeypatch.setenv("STATE_MACHINE_ARN", "unused")

    with (
        patch("api.create_game._load_default_config", return_value=merge_game_config()),
        patch("api.create_game.boto3") as boto,
    ):
        response = lambda_handler(_creator_event("{not json"), None)

    assert response["statusCode"] == 400
    boto.resource.assert_not_called()
    boto.client.assert_not_called()


def test_a_game_whose_execution_cannot_be_started_is_not_left_running(
    deployed_tables: Any,
) -> None:
    games, _ = deployed_tables
    stepfunctions = Mock()
    stepfunctions.start_execution.side_effect = ClientError(
        {"Error": {"Code": "ThrottlingException"}}, "StartExecution"
    )

    with (
        patch("api.create_game._load_default_config", return_value=merge_game_config()),
        patch("api.create_game.boto3.client", return_value=stepfunctions),
    ):
        response = lambda_handler(_creator_event({}), None)

    assert response["statusCode"] == 503
    assert games.scan()["Items"] == []


def _create_with_budget(deployed_tables: Any, budget: float) -> dict[str, Any]:
    stepfunctions = Mock()
    with (
        patch("api.create_game._load_default_config", return_value=merge_game_config()),
        patch("api.create_game.boto3.client", return_value=stepfunctions),
    ):
        response = lambda_handler(_creator_event({"budget": {"maxSpendUsd": budget}}), None)
    assert response["statusCode"] == 201
    stepfunctions.start_execution.assert_called_once()
    body: dict[str, Any] = json.loads(response["body"])
    return body


def test_a_budget_far_below_the_estimate_warns(deployed_tables: Any) -> None:
    body = _create_with_budget(deployed_tables, 0.01)

    assert body["warning"] == "The configured budget is below the estimated game cost."


def test_a_budget_far_above_the_estimate_warns(deployed_tables: Any) -> None:
    body = _create_with_budget(deployed_tables, 1000)

    assert body["warning"] == "The configured budget is much higher than the estimated game cost."


_ESTIMATE = {"minimum": 2.0, "maximum": 4.0}


@pytest.mark.parametrize(
    ("budget", "expected"),
    [
        (1.99, "The configured budget is below the estimated game cost."),
        (2.0, None),
        (4.0, None),
        (20.0, None),
        (20.01, "The configured budget is much higher than the estimated game cost."),
    ],
)
def test_budget_warning_boundaries(budget: float, expected: str | None) -> None:
    assert _budget_warning(budget, _ESTIMATE) == expected


@pytest.mark.parametrize(
    "body",
    ["[]", "0", "false", '"text"', "null", '{"budget": {"maxSpendUsd": 1e999}}', "NaN"],
)
def test_create_game_rejects_non_object_and_non_finite_bodies(monkeypatch: Any, body: str) -> None:
    monkeypatch.setenv("GAMES_TABLE_NAME", "unused")
    monkeypatch.setenv("STATE_MACHINE_ARN", "unused")

    with (
        patch("api.create_game._load_default_config", return_value=merge_game_config()),
        patch("api.create_game.boto3.client") as boto_client,
    ):
        response = lambda_handler(_creator_event(body), None)

    assert response["statusCode"] == 400
    boto_client.return_value.start_execution.assert_not_called()


def _estimate_for(timing: dict[str, int]) -> dict[str, float]:
    config = merge_game_config({"timing": timing})
    estimate: dict[str, float] = _estimate_cost(config, load_catalog())
    return estimate


def test_the_cost_estimate_scales_with_the_turn_limit_and_order_retries() -> None:
    short, default, long = (_estimate_for({"maxGameTurns": turns}) for turns in (1, 6, 12))

    assert short["maximum"] < default["maximum"] < long["maximum"]
    assert long["maximum"] == pytest.approx(default["maximum"] * 2, rel=0.01)
    assert (
        _estimate_for({"orderRetryLimit": 5})["maximum"]
        > _estimate_for({"orderRetryLimit": 0})["maximum"]
    )
