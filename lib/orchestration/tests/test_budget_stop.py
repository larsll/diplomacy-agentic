from decimal import Decimal
from typing import Any

import boto3
from moto import mock_aws

from orchestration.budget_stop import lambda_handler


@mock_aws
def test_budget_stop_marks_game_and_writes_frame(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    games = _table(dynamodb, "games")
    frames = _table(dynamodb, "frames")
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    games.put_item(
        Item={
            "PK": "GAME#game-123",
            "SK": "META",
            "status": "RUNNING",
            "totalSpendUsd": Decimal("0.11"),
            "resolvedConfig": {"budget": {"maxSpendUsd": Decimal("0.10")}},
        }
    )

    assert lambda_handler(
        {
            "gameId": "game-123",
            "phase": "1901-SPRING-MOVEMENT",
            "timestamp": "2026-09-21T00:00:00Z",
        },
        None,
    ) == {"budgetStopped": True}

    game = games.get_item(Key={"PK": "GAME#game-123", "SK": "META"})["Item"]
    assert game["status"] == "BUDGET_STOPPED"
    frame = frames.get_item(Key={"PK": "GAME#game-123", "SK": "FRAME#00001"})["Item"]
    assert frame["type"] == "BUDGET_STOPPED"
    assert frame["payload"] == {"totalSpendUsd": Decimal("0.11"), "maxSpendUsd": Decimal("0.1")}


@mock_aws
def test_budget_stop_leaves_game_running_below_limit(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    games = _table(dynamodb, "games")
    _table(dynamodb, "frames")
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    games.put_item(
        Item={
            "PK": "GAME#game-123",
            "SK": "META",
            "status": "RUNNING",
            "totalSpendUsd": Decimal("0.09"),
            "resolvedConfig": {"budget": {"maxSpendUsd": Decimal("0.10")}},
        }
    )

    assert lambda_handler(
        {
            "gameId": "game-123",
            "phase": "1901-SPRING-MOVEMENT",
            "timestamp": "2026-09-21T00:00:00Z",
        },
        None,
    ) == {"budgetStopped": False}
    assert games.get_item(Key={"PK": "GAME#game-123", "SK": "META"})["Item"]["status"] == "RUNNING"


def _table(dynamodb: Any, name: str) -> Any:
    return dynamodb.create_table(
        TableName=name,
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
