"""Tests for the read/list/abort Lambda handlers backing the Replay & New Game SPA."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any
from unittest.mock import Mock, patch

import boto3
from moto import mock_aws

from api.abort_game import lambda_handler as abort_game
from api.delete_game import lambda_handler as delete_game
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
            {"AttributeName": "recordType", "AttributeType": "S"},
            {"AttributeName": "createdAt", "AttributeType": "S"},
        ],
        GlobalSecondaryIndexes=[
            {
                "IndexName": "ByCreatedAt",
                "KeySchema": [
                    {"AttributeName": "recordType", "KeyType": "HASH"},
                    {"AttributeName": "createdAt", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            }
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


# Issue 118: handlers now authorize on the Cognito group claim, so test events carry
# a group. These helpers build events for the relevant role.
def _creator_claims() -> dict[str, Any]:
    return {"sub": "user-1", "cognito:groups": ["GameCreators"]}


def _viewer_claims() -> dict[str, Any]:
    return {"sub": "user-1", "cognito:groups": ["GameViewers"]}


@mock_aws
def test_get_game_returns_meta_item(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    table = _games_table(dynamodb)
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
    monkeypatch.setenv("STATE_MACHINE_ARN", _STATE_MACHINE_ARN)

    with patch("api.get_game.boto3.client", return_value=_stepfunctions_stub("RUNNING")):
        response = get_game(
            {
                "pathParameters": {"gameId": "abc"},
                "requestContext": {"authorizer": {"claims": _creator_claims()}},
            },
            None,
        )

    assert response["statusCode"] == 200
    assert json.loads(response["body"])["totalSpendUsd"] == 1.5


@mock_aws
def test_get_game_aggregates_embedded_usage_without_double_counting(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    games = _games_table(dynamodb)
    frames = _frames_table(dynamodb)
    games.put_item(
        Item={
            "PK": "GAME#abc",
            "SK": "META",
            "status": "RUNNING",
            "resolvedConfig": {"map": "standard"},
            "totalSpendUsd": Decimal("0.3"),
            "createdAt": "2026-01-01T00:00:00+00:00",
            "createdBy": "user-1",
        }
    )
    usage = {
        "logicalTurnId": "turn-1",
        "invocations": [{"invocationId": "call-1"}],
        "inputTokens": 100,
        "outputTokens": 20,
        "cacheReadInputTokens": 0,
        "cacheWriteInputTokens": 0,
        "latencyMs": 50,
        "costUsd": Decimal("0.3"),
    }
    for sequence, power in (("00001", "FRANCE"), ("00002", "FRANCE")):
        frames.put_item(
            Item={
                "PK": "GAME#abc",
                "SK": f"FRAME#{sequence}",
                "type": "ORDER_SUBMITTED",
                "phase": "1901-SPRING-MOVEMENT",
                "timestamp": "2026-01-01T00:00:00+00:00",
                "payload": {"power": power, "usage": usage},
            }
        )
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    monkeypatch.setenv("STATE_MACHINE_ARN", _STATE_MACHINE_ARN)

    with patch("api.get_game.boto3.client", return_value=_stepfunctions_stub("RUNNING")):
        body = json.loads(
            get_game(
                {
                    "pathParameters": {"gameId": "abc"},
                    "requestContext": {"authorizer": {"claims": _creator_claims()}},
                },
                None,
            )["body"]
        )

    assert body["spendBreakdown"]["total"] == {
        "logicalTurns": 1,
        "invocations": 1,
        "inputTokens": 100,
        "outputTokens": 20,
        "cacheReadInputTokens": 0,
        "cacheWriteInputTokens": 0,
        "latencyMs": 50,
        "costUsd": 0.3,
    }


@mock_aws
def test_get_game_reconciles_a_finished_execution(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    table = _games_table(dynamodb)
    frames = _frames_table(dynamodb)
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
    frames.put_item(
        Item={
            "PK": "GAME#abc",
            "SK": "FRAME#00001",
            "type": "ORDER_SUBMITTED",
            "phase": "1901-SPRING-NEGOTIATION",
            "timestamp": "2026-01-01T00:00:00+00:00",
        }
    )
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    monkeypatch.setenv("STATE_MACHINE_ARN", _STATE_MACHINE_ARN)

    with patch("api.get_game.boto3.client", return_value=_stepfunctions_stub("SUCCEEDED")):
        response = get_game(
            {
                "pathParameters": {"gameId": "abc"},
                "requestContext": {"authorizer": {"claims": _creator_claims()}},
            },
            None,
        )

    assert json.loads(response["body"])["status"] == "COMPLETED"
    stored = table.get_item(Key={"PK": "GAME#abc", "SK": "META"})["Item"]
    assert stored["status"] == "COMPLETED"
    # regression: opening a game's detail page must finalize stats, not just freeze status
    assert stored["stats"]["frameCount"] == 1


@mock_aws
def test_get_game_returns_404_when_missing(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    _games_table(dynamodb)
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")

    response = get_game(
        {
            "pathParameters": {"gameId": "missing"},
            "requestContext": {"authorizer": {"claims": _creator_claims()}},
        },
        None,
    )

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
                "recordType": "GAME",
                "status": "RUNNING",
                "createdAt": created_at,
                "createdBy": "user-1",
                "totalSpendUsd": Decimal("0"),
            }
        )
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv("STATE_MACHINE_ARN", _STATE_MACHINE_ARN)

    with patch("api.list_games.boto3.client", return_value=_stepfunctions_stub("RUNNING")):
        response = list_games(
            {
                "queryStringParameters": None,
                "requestContext": {"authorizer": {"claims": _creator_claims()}},
            },
            None,
        )

    games = json.loads(response["body"])["games"]
    assert [game["gameId"] for game in games] == ["newer", "older"]


@mock_aws
def test_list_games_serializes_decimal_stats(monkeypatch: Any) -> None:
    # regression: DynamoDB returns Decimal for numeric attributes, and json.dumps can't
    # serialize those directly.
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    table = _games_table(dynamodb)
    table.put_item(
        Item={
            "PK": "GAME#abc",
            "SK": "META",
            "recordType": "GAME",
            "status": "COMPLETED",
            "createdAt": "2026-01-01T00:00:00+00:00",
            "createdBy": "user-1",
            "totalSpendUsd": Decimal("0"),
            "stats": {
                "frameCount": Decimal("182"),
                "turnCount": Decimal("2"),
                "endReason": "COMPLETED",
                "endedAt": "2026-01-01T00:00:00+00:00",
            },
        }
    )
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv("STATE_MACHINE_ARN", _STATE_MACHINE_ARN)

    response = list_games(
        {
            "queryStringParameters": None,
            "requestContext": {"authorizer": {"claims": _creator_claims()}},
        },
        None,
    )

    assert response["statusCode"] == 200
    stats = json.loads(response["body"])["games"][0]["stats"]
    assert stats == {
        "frameCount": 182,
        "turnCount": 2,
        "endReason": "COMPLETED",
        "endedAt": "2026-01-01T00:00:00+00:00",
    }


@mock_aws
def test_list_games_paginates_in_pages_of_twenty(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    table = _games_table(dynamodb)
    for index in range(25):
        table.put_item(
            Item={
                "PK": f"GAME#{index:02d}",
                "SK": "META",
                "recordType": "GAME",
                "status": "RUNNING",
                "createdAt": f"2026-01-{index + 1:02d}T00:00:00+00:00",
                "createdBy": "user-1",
                "totalSpendUsd": Decimal("0"),
            }
        )
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv("STATE_MACHINE_ARN", _STATE_MACHINE_ARN)

    with patch("api.list_games.boto3.client", return_value=_stepfunctions_stub("RUNNING")):
        first = list_games(
            {
                "queryStringParameters": None,
                "requestContext": {"authorizer": {"claims": _creator_claims()}},
            },
            None,
        )
        first_body = json.loads(first["body"])
        assert len(first_body["games"]) == 20
        assert "nextCursor" in first_body

        second = list_games(
            {
                "queryStringParameters": {"cursor": first_body["nextCursor"]},
                "requestContext": {"authorizer": {"claims": _creator_claims()}},
            },
            None,
        )
        second_body = json.loads(second["body"])
        assert len(second_body["games"]) == 5
        assert "nextCursor" not in second_body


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
        {
            "pathParameters": {"gameId": "abc"},
            "queryStringParameters": None,
            "requestContext": {"authorizer": {"claims": _viewer_claims()}},
        },
        None,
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
        response = abort_game(
            {
                "pathParameters": {"gameId": "abc"},
                "requestContext": {"authorizer": {"claims": _creator_claims()}},
            },
            None,
        )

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

    response = abort_game(
        {
            "pathParameters": {"gameId": "abc"},
            "requestContext": {"authorizer": {"claims": _creator_claims()}},
        },
        None,
    )

    assert response["statusCode"] == 409


def _auth_event(
    game_id: str = "abc",
    sub: str = "user-1",
    groups: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "pathParameters": {"gameId": game_id},
        "requestContext": {
            "authorizer": {
                "claims": {
                    "sub": sub,
                    "cognito:groups": groups if groups is not None else ["GameCreators"],
                }
            }
        },
    }


@mock_aws
def test_delete_game_removes_meta_and_frames(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    games_table = _games_table(dynamodb)
    frames_table = _frames_table(dynamodb)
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
    for sequence in ("00001", "00002"):
        frames_table.put_item(
            Item={
                "PK": "GAME#abc",
                "SK": f"FRAME#{sequence}",
                "type": "BOARD_STATE",
                "phase": "S1901M",
                "timestamp": "2026-01-01T00:00:00+00:00",
            }
        )
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")

    response = delete_game(_auth_event(), None)

    assert response["statusCode"] == 200
    body = json.loads(response["body"])
    assert body["deleted"] is True
    assert body["deletedFrames"] == 2
    assert "Item" not in games_table.get_item(Key={"PK": "GAME#abc", "SK": "META"})
    frames = frames_table.query(
        KeyConditionExpression=boto3.dynamodb.conditions.Key("PK").eq("GAME#abc")
    )["Items"]
    assert frames == []


@mock_aws
def test_delete_game_returns_404_when_missing(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    _games_table(dynamodb)
    _frames_table(dynamodb)
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")

    response = delete_game(_auth_event(), None)

    assert response["statusCode"] == 404


@mock_aws
def test_delete_game_rejects_non_creator(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    games_table = _games_table(dynamodb)
    _frames_table(dynamodb)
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
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")

    response = delete_game(_auth_event(sub="user-2"), None)

    assert response["statusCode"] == 403
    assert "Item" in games_table.get_item(Key={"PK": "GAME#abc", "SK": "META"})


@mock_aws
def test_delete_game_allows_any_caller_for_local_dev_user(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    games_table = _games_table(dynamodb)
    _frames_table(dynamodb)
    games_table.put_item(
        Item={
            "PK": "GAME#abc",
            "SK": "META",
            "status": "ABORTED",
            "createdAt": "2026-01-01T00:00:00+00:00",
            "createdBy": "local-dev-user",
            "totalSpendUsd": Decimal("0"),
        }
    )
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")

    response = delete_game(_auth_event(sub="user-2"), None)

    assert response["statusCode"] == 200
    assert "Item" not in games_table.get_item(Key={"PK": "GAME#abc", "SK": "META"})


@mock_aws
def test_delete_game_rejects_running_game(monkeypatch: Any) -> None:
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
    monkeypatch.setenv("STATE_MACHINE_ARN", _STATE_MACHINE_ARN)
    # Large threshold so a game with recent activity is treated as genuinely running,
    # not hung, even though the (fixed) test timestamps are well in the past.
    monkeypatch.setenv("HUNG_AFTER_SECONDS", "9999999999")

    with patch("api.delete_game.boto3.client", return_value=_stepfunctions_stub("RUNNING")):
        response = delete_game(_auth_event(), None)

    assert response["statusCode"] == 409
    assert "Item" in games_table.get_item(Key={"PK": "GAME#abc", "SK": "META"})


@mock_aws
def test_delete_game_allows_hung_game(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    games_table = _games_table(dynamodb)
    _frames_table(dynamodb)
    games_table.put_item(
        Item={
            "PK": "GAME#abc",
            "SK": "META",
            "status": "RUNNING",
            "createdAt": "2025-01-01T00:00:00+00:00",
            "createdBy": "user-1",
            "totalSpendUsd": Decimal("0"),
        }
    )
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    monkeypatch.setenv("STATE_MACHINE_ARN", _STATE_MACHINE_ARN)
    monkeypatch.setenv("HUNG_AFTER_SECONDS", "60")

    with patch("api.delete_game.boto3.client", return_value=_stepfunctions_stub("RUNNING")):
        response = delete_game(_auth_event(), None)

    assert response["statusCode"] == 200
    assert "Item" not in games_table.get_item(Key={"PK": "GAME#abc", "SK": "META"})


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

    response = get_config({"requestContext": {"authorizer": {"claims": _viewer_claims()}}}, None)

    body = json.loads(response["body"])
    assert body["defaultConfig"]["promptVersion"] == default_config["promptVersion"]
    assert {entry["provider"] for entry in body["modelCatalog"]} == {
        "bedrock-runtime",
        "bedrock-mantle",
    }
