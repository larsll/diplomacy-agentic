import json
from decimal import Decimal
from typing import Any
from unittest.mock import Mock, patch

import boto3
from moto import mock_aws

from api.create_game import lambda_handler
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
    assert response_body["costEstimateUsd"]["minimum"] > 0
    assert response_body["costEstimateUsd"]["maximum"] > response_body["costEstimateUsd"]["minimum"]
    # Default deployment models are cheap enough that the default $5 budget is expected
    # to trigger the "budget much higher than estimate" warning; that's not a bug.
    assert response_body.get("warning") in (
        None,
        "The configured budget is much higher than the estimated game cost.",
    )


def test_create_game_rejects_invalid_config_without_starting_execution(monkeypatch: Any) -> None:
    monkeypatch.setenv("GAMES_TABLE_NAME", "unused")
    monkeypatch.setenv("STATE_MACHINE_ARN", "unused")

    with patch("api.create_game._load_default_config", return_value=merge_game_config()):
        response = lambda_handler(
            {
                "body": json.dumps({"budget": {"maxSpendUsd": 0}}),
                "requestContext": {
                    "authorizer": {
                        "claims": {"sub": "user-123", "cognito:groups": ["GameCreators"]}
                    }
                },
            },
            None,
        )

    assert response["statusCode"] == 400
