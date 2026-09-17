"""Tests for the read/list/abort Lambda handlers backing the Replay & New Game SPA."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any
from unittest.mock import Mock, patch

import boto3
from moto import mock_aws

from api.abort_game import lambda_handler as abort_game
from api.get_config import lambda_handler as get_config
from api.get_frames import lambda_handler as get_frames
from api.get_game import lambda_handler as get_game
from api.list_games import lambda_handler as list_games
from config.game_config import merge_game_config

_STATE_MACHINE_ARN = "arn:aws:states:eu-central-1:111111111111:stateMachine:x"


def _games_table(dynamodb: Any) -> Any:
    return dynamodb.create_table(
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


def _frames_table(dynamodb: Any) -> Any:
    return dynamodb.create_table(
        TableName="frames",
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


def _stepfunctions_stub(status: str) -> Any:
    stub = Mock()
    stub.describe_execution.return_value = {"status": status}
    return stub


@mock_aws
def test_get_game_returns_meta_item(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    table = _games_table(dynamodb)
    _frames_table(dynamodb)
    table.put_item(
        Item={
            "PK": "GAME#abc",
            "SK": "META",
            "status": "RUNNING",
            "resolvedConfig": {"map": "standard"},
            "totalSpendUsd": Decimal("1.5"),
            "createdAt": "2026-01-01T00:00:00+00:00",
            "createdBy": "user-1",
        }
    )
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    monkeypatch.setenv("STATE_MACHINE_ARN", _STATE_MACHINE_ARN)

    with patch("api.get_game.boto3.client", return_value=_stepfunctions_stub("RUNNING")):
        response = get_game({"pathParameters": {"gameId": "abc"}}, None)

    assert response["statusCode"] == 200
    body = json.loads(response["body"])
    assert body["totalSpendUsd"] == 1.5
    assert "spendBreakdown" in body
    assert body["spendBreakdown"]["total"]["invocations"] == 0


@mock_aws
def test_get_game_spend_breakdown_aggregates_usage_frames(monkeypatch: Any) -> None:
    """spendBreakdown returns per-power, per-phase, and total buckets."""
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    games_table = _games_table(dynamodb)
    frames_table = _frames_table(dynamodb)
    games_table.put_item(
        Item={
            "PK": "GAME#abc",
            "SK": "META",
            "status": "RUNNING",
            "resolvedConfig": {"map": "standard"},
            "totalSpendUsd": Decimal("0.02"),
            "createdAt": "2026-01-01T00:00:00+00:00",
            "createdBy": "user-1",
        }
    )
    usage_frames = [
        {
            "PK": "GAME#abc",
            "SK": "FRAME#00001",
            "type": "USAGE_REPORTED",
            "phase": "orders",
            "timestamp": "2026-01-01T00:01:00+00:00",
            "payload": {
                "power": "FRANCE",
                "modelId": "global.anthropic.claude-sonnet-5",
                "costUsd": Decimal("0.01"),
                "costComputed": True,
                "inputTokens": 1000,
                "outputTokens": 500,
                "cacheReadInputTokens": 100,
                "cacheWriteInputTokens": 50,
                "latencyMs": 3500,
            },
        },
        {
            "PK": "GAME#abc",
            "SK": "FRAME#00002",
            "type": "USAGE_REPORTED",
            "phase": "retreats",
            "timestamp": "2026-01-01T00:02:00+00:00",
            "payload": {
                "power": "GERMANY",
                "modelId": "global.anthropic.claude-sonnet-5",
                "costUsd": Decimal("0.01"),
                "costComputed": True,
                "inputTokens": 800,
                "outputTokens": 400,
                "cacheReadInputTokens": 0,
                "cacheWriteInputTokens": 0,
                "latencyMs": 2100,
            },
        },
    ]
    for item in usage_frames:
        frames_table.put_item(Item=item)
    # A non-usage frame that should be excluded from the breakdown
    frames_table.put_item(
        Item={
            "PK": "GAME#abc",
            "SK": "FRAME#00003",
            "type": "BOARD_STATE",
            "phase": "S1901M",
            "timestamp": "2026-01-01T00:03:00+00:00",
            "payload": {"turn": 1},
        }
    )
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    monkeypatch.setenv("STATE_MACHINE_ARN", _STATE_MACHINE_ARN)

    with patch("api.get_game.boto3.client", return_value=_stepfunctions_stub("RUNNING")):
        response = get_game({"pathParameters": {"gameId": "abc"}}, None)

    assert response["statusCode"] == 200
    body = json.loads(response["body"])
    breakdown = body["spendBreakdown"]

    # Total
    assert breakdown["total"]["invocations"] == 2
    assert breakdown["total"]["inputTokens"] == 1800
    assert breakdown["total"]["outputTokens"] == 900
    assert abs(breakdown["total"]["costUsd"] - 0.02) < 1e-9

    # Per power
    assert breakdown["byPower"]["FRANCE"]["invocations"] == 1
    assert breakdown["byPower"]["FRANCE"]["inputTokens"] == 1000
    assert breakdown["byPower"]["GERMANY"]["invocations"] == 1
    assert breakdown["byPower"]["GERMANY"]["inputTokens"] == 800

    # Per phase
    assert breakdown["byPhase"]["orders"]["invocations"] == 1
    assert breakdown["byPhase"]["retreats"]["invocations"] == 1


@mock_aws
def test_get_game_spend_breakdown_empty_when_no_usage_frames(monkeypatch: Any) -> None:
    """spendBreakdown returns zeroed buckets when there are no USAGE_REPORTED frames."""
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    games_table = _games_table(dynamodb)
    _frames_table(dynamodb)
    games_table.put_item(
        Item={
            "PK": "GAME#abc",
            "SK": "META",
            "status": "RUNNING",
            "resolvedConfig": {"map": "standard"},
            "totalSpendUsd": Decimal("0"),
            "createdAt": "2026-01-01T00:00:00+00:00",
            "createdBy": "user-1",
        }
    )
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    monkeypatch.setenv("STATE_MACHINE_ARN", _STATE_MACHINE_ARN)

    with patch("api.get_game.boto3.client", return_value=_stepfunctions_stub("RUNNING")):
        response = get_game({"pathParameters": {"gameId": "abc"}}, None)

    assert response["statusCode"] == 200
    body = json.loads(response["body"])
    breakdown = body["spendBreakdown"]
    assert breakdown["total"]["invocations"] == 0
    assert breakdown["total"]["costUsd"] == 0
    assert breakdown["byPower"] == {}
    assert breakdown["byPhase"] == {}


@mock_aws
def test_get_game_reconciles_a_finished_execution(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    table = _games_table(dynamodb)
    _frames_table(dynamodb)
    table.put_item(
        Item={
            "PK": "GAME#abc",
            "SK": "META",
            "status": "RUNNING",
            "resolvedConfig": {"map": "standard"},
            "totalSpendUsd": Decimal("1.5"),
            "createdAt": "2026-01-01T00:00:00+00:00",
            "createdBy": "user-1",
        }
    )
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    monkeypatch.setenv("STATE_MACHINE_ARN", _STATE_MACHINE_ARN)

    with patch("api.get_game.boto3.client", return_value=_stepfunctions_stub("SUCCEEDED")):
        response = get_game({"pathParameters": {"gameId": "abc"}}, None)

    assert json.loads(response["body"])["status"] == "COMPLETED"
    stored = table.get_item(Key={"PK": "GAME#abc", "SK": "META"})["Item"]
    assert stored["status"] == "COMPLETED"


@mock_aws
def test_get_game_returns_404_when_missing(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    _games_table(dynamodb)
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")

    response = get_game({"pathParameters": {"gameId": "missing"}}, None)

    assert response["statusCode"] == 404


@mock_aws
def test_list_games_sorts_newest_first(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    table = _games_table(dynamodb)
    game_records = [
        ("older", "2026-01-01T00:00:00+00:00"),
        ("newer", "2026-02-01T00:00:00+00:00"),
    ]
    for game_id, created_at in game_records:
        table.put_item(
            Item={
                "PK": f"GAME#{game_id}",
                "SK": "META",
                "status": "RUNNING",
                "createdAt": created_at,
                "createdBy": "user-1",
                "totalSpendUsd": Decimal("0"),
            }
        )
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv("STATE_MACHINE_ARN", _STATE_MACHINE_ARN)

    with patch("api.list_games.boto3.client", return_value=_stepfunctions_stub("RUNNING")):
        response = list_games({"queryStringParameters": None}, None)

    games = json.loads(response["body"])["games"]
    assert [game["gameId"] for game in games] == ["newer", "older"]


@mock_aws
def test_get_frames_returns_frames_in_order(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    table = _frames_table(dynamodb)
    for sequence in (1, 2):
        table.put_item(
            Item={
                "PK": "GAME#abc",
                "SK": f"FRAME#{sequence:05d}",
                "type": "BOARD_STATE",
                "phase": "S1901M",
                "timestamp": "2026-01-01T00:00:00+00:00",
                "payload": {"turn": sequence},
            }
        )
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")

    response = get_frames(
        {"pathParameters": {"gameId": "abc"}, "queryStringParameters": None}, None
    )

    frames = json.loads(response["body"])["frames"]
    assert [frame["sequence"] for frame in frames] == ["00001", "00002"]
    assert "nextCursor" not in json.loads(response["body"])


@mock_aws
def test_abort_game_stops_execution_and_writes_frame(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    games_table = _games_table(dynamodb)
    _frames_table(dynamodb)
    games_table.put_item(
        Item={
            "PK": "GAME#abc",
            "SK": "META",
            "status": "RUNNING",
            "createdAt": "2026-01-01T00:00:00+00:00",
            "createdBy": "user-1",
            "totalSpendUsd": Decimal("0"),
        }
    )
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    monkeypatch.setenv(
        "STATE_MACHINE_ARN", "arn:aws:states:eu-central-1:111111111111:stateMachine:stub"
    )
    stepfunctions_client = Mock()
    boto3_client = boto3.client

    def client(service_name: str, *args: Any, **kwargs: Any) -> Any:
        if service_name == "stepfunctions":
            return stepfunctions_client
        return boto3_client(service_name, *args, **kwargs)

    with patch("api.abort_game.boto3.client", side_effect=client):
        response = abort_game({"pathParameters": {"gameId": "abc"}}, None)

    assert response["statusCode"] == 200
    stepfunctions_client.stop_execution.assert_called_once_with(
        executionArn="arn:aws:states:eu-central-1:111111111111:execution:stub:abc",
        cause="Manually aborted via API.",
    )
    stored_game = games_table.get_item(Key={"PK": "GAME#abc", "SK": "META"})["Item"]
    assert stored_game["status"] == "ABORTED"
    frame = dynamodb.Table("frames").get_item(Key={"PK": "GAME#abc", "SK": "FRAME#00001"})["Item"]
    assert frame["type"] == "ABORTED"


@mock_aws
def test_abort_game_rejects_non_running_game(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    games_table = _games_table(dynamodb)
    games_table.put_item(
        Item={
            "PK": "GAME#abc",
            "SK": "META",
            "status": "ABORTED",
            "createdAt": "2026-01-01T00:00:00+00:00",
            "createdBy": "user-1",
            "totalSpendUsd": Decimal("0"),
        }
    )
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv("STATE_MACHINE_ARN", "unused")

    response = abort_game({"pathParameters": {"gameId": "abc"}}, None)

    assert response["statusCode"] == 409


@mock_aws
def test_get_config_returns_defaults_and_catalog(monkeypatch: Any) -> None:
    default_config = merge_game_config()
    boto3.client("ssm", region_name="eu-central-1").put_parameter(
        Name="/ai-diplomacy/dev/default-game-config",
        Value=json.dumps(default_config),
        Type="String",
    )
    monkeypatch.setenv(
        "DEFAULT_GAME_CONFIG_PARAMETER_NAME", "/ai-diplomacy/dev/default-game-config"
    )

    response = get_config({}, None)

    body = json.loads(response["body"])
    assert body["defaultConfig"]["promptVersion"] == default_config["promptVersion"]
    assert any(entry["provider"] == "bedrock" for entry in body["modelCatalog"])
