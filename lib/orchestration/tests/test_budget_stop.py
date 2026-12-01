from decimal import Decimal
from typing import Any
from unittest.mock import patch

import boto3
import pytest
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


_EVENT = {
    "gameId": "game-123",
    "phase": "1901-SPRING-MOVEMENT",
    "timestamp": "2026-09-21T00:00:00Z",
}


def _setup(monkeypatch: Any, **meta: Any) -> tuple[Any, Any]:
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
            "resolvedConfig": {"budget": {"maxSpendUsd": Decimal("0.10")}},
            **meta,
        }
    )
    return games, frames


@mock_aws
def test_budget_stop_triggers_when_spend_equals_the_limit(monkeypatch: Any) -> None:
    games, _ = _setup(monkeypatch, totalSpendUsd=Decimal("0.10"))

    assert lambda_handler(_EVENT, None) == {"budgetStopped": True}
    assert games.get_item(Key={"PK": "GAME#game-123", "SK": "META"})["Item"]["status"] == (
        "BUDGET_STOPPED"
    )


@mock_aws
def test_budget_stop_finalizes_the_game_with_stats(monkeypatch: Any) -> None:
    games, _ = _setup(monkeypatch, totalSpendUsd=Decimal("0.11"))

    lambda_handler(_EVENT, None)

    stats = games.get_item(Key={"PK": "GAME#game-123", "SK": "META"})["Item"]["stats"]
    assert stats["endReason"] == "BUDGET_STOPPED"
    assert stats["frameCount"] == 1
    assert stats["endedAt"] == "2026-09-21T00:00:00Z"


@mock_aws
def test_budget_stop_fails_for_a_missing_game(monkeypatch: Any) -> None:
    _setup(monkeypatch, totalSpendUsd=Decimal("0.11"))

    with pytest.raises(ValueError, match="other-game not found"):
        lambda_handler({**_EVENT, "gameId": "other-game"}, None)


@pytest.mark.parametrize("status", ["ABORTED", "BUDGET_STOPPED", "COMPLETED"])
@mock_aws
def test_budget_stop_does_nothing_when_the_game_already_stopped(
    monkeypatch: Any, status: str
) -> None:
    # Lost race: another path already moved the game out of RUNNING.
    games, frames = _setup(monkeypatch, totalSpendUsd=Decimal("0.50"), status=status)

    assert lambda_handler(_EVENT, None) == {"budgetStopped": False}

    item = games.get_item(Key={"PK": "GAME#game-123", "SK": "META"})["Item"]
    assert item["status"] == status
    assert "stats" not in item
    assert frames.scan()["Items"] == []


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


@mock_aws
def test_a_budget_stop_interrupted_before_finalizing_completes_on_retry(monkeypatch: Any) -> None:
    games, frames = _setup(monkeypatch, totalSpendUsd=Decimal("0.11"))
    with (
        patch("orchestration.budget_stop.finalize_game", side_effect=RuntimeError("down")),
        pytest.raises(RuntimeError),
    ):
        lambda_handler(_EVENT, None)
    assert games.get_item(Key={"PK": "GAME#game-123", "SK": "META"})["Item"]["status"] == "RUNNING"

    assert lambda_handler(_EVENT, None) == {"budgetStopped": True}

    item = games.get_item(Key={"PK": "GAME#game-123", "SK": "META"})["Item"]
    assert item["status"] == "BUDGET_STOPPED"
    assert [frame["type"] for frame in frames.scan()["Items"]] == ["BUDGET_STOPPED"]
