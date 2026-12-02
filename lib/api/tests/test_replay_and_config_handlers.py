"""Tests for the read/list/abort Lambda handlers backing the Replay & New Game SPA."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import Mock, patch

import boto3
import pytest
from moto import mock_aws

from api.abort_game import lambda_handler as abort_game
from api.delete_game import lambda_handler as delete_game
from api.get_config import lambda_handler as get_config
from api.get_frames import lambda_handler as get_frames
from api.get_game import lambda_handler as get_game
from api.list_games import lambda_handler as list_games
from config.catalog import load_catalog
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


def _ago(seconds: float = 0) -> str:
    return (datetime.now(UTC) - timedelta(seconds=seconds)).isoformat()


@pytest.fixture(autouse=True)
def _deployed_environment(monkeypatch: Any) -> None:
    # Hung detection reads the frames table; without these a RUNNING game's activity lookup
    # fails silently and the game stays RUNNING by accident. Tests that read a RUNNING game must
    # provision the frames table and use timestamps relative to now.
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    monkeypatch.setenv("STATE_MACHINE_ARN", _STATE_MACHINE_ARN)
    monkeypatch.setenv("HUNG_AFTER_SECONDS", "3600")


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
            "createdAt": _ago(60),
            "createdBy": "user-1",
        }
    )

    with patch("api.get_game.boto3.client", return_value=_stepfunctions_stub("RUNNING")):
        response = get_game(
            {
                "pathParameters": {"gameId": "abc"},
                "requestContext": {"authorizer": {"claims": _creator_claims()}},
            },
            None,
        )

    assert response["statusCode"] == 200
    body = json.loads(response["body"])
    assert body["totalSpendUsd"] == 1.5
    assert body["status"] == "RUNNING"
    assert table.get_item(Key={"PK": "GAME#abc", "SK": "META"})["Item"]["status"] == "RUNNING"


def _spend_breakdown_for(monkeypatch: Any, frames_to_write: list[dict[str, Any]]) -> dict[str, Any]:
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
            "createdAt": _ago(120),
            "createdBy": "user-1",
        }
    )
    for sequence, frame in enumerate(frames_to_write, start=1):
        frames.put_item(
            Item={
                "PK": "GAME#abc",
                "SK": f"FRAME#{sequence:05d}",
                "phase": "1901-SPRING-MOVEMENT",
                "timestamp": _ago(60),
                **frame,
            }
        )

    with patch("api.get_game.boto3.client", return_value=_stepfunctions_stub("RUNNING")):
        response = get_game(
            {
                "pathParameters": {"gameId": "abc"},
                "requestContext": {"authorizer": {"claims": _creator_claims()}},
            },
            None,
        )
    body = json.loads(response["body"])
    assert body["status"] == "RUNNING"
    breakdown: dict[str, Any] = body["spendBreakdown"]
    return breakdown


def _token_usage(**overrides: Any) -> dict[str, Any]:
    return {
        "modelCallCount": 2,
        "inputTokens": 1000,
        "outputTokens": 500,
        "cacheReadInputTokens": 100,
        "cacheWriteInputTokens": 25,
        "modelId": "qwen.qwen3-32b",
        **overrides,
    }


@mock_aws
def test_get_game_spend_breakdown_uses_frame_token_usage_once_per_logical_turn(
    monkeypatch: Any,
) -> None:
    breakdown = _spend_breakdown_for(
        monkeypatch,
        [
            # One negotiation turn writes several frames that repeat the same usage.
            {
                "type": "MESSAGE",
                "payload": {
                    "from": "FRANCE",
                    "to": "ENGLAND",
                    "round": 1,
                    "tokenUsage": _token_usage(),
                },
            },
            {
                "type": "MESSAGE",
                "payload": {
                    "from": "FRANCE",
                    "to": "GERMANY",
                    "round": 1,
                    "tokenUsage": _token_usage(),
                },
            },
            {
                "type": "NEGOTIATION_READY",
                "payload": {"power": "FRANCE", "round": 1, "tokenUsage": _token_usage()},
            },
            # Written before READY frames carried `round`: still one request per power and phase.
            {
                "type": "NEGOTIATION_READY",
                "payload": {"power": "FRANCE", "tokenUsage": _token_usage()},
            },
            # A later round is a separate request, even with no messages.
            {
                "type": "NEGOTIATION_READY",
                "payload": {"power": "FRANCE", "round": 2, "tokenUsage": _token_usage()},
            },
            {
                "type": "ORDER_SUBMITTED",
                "payload": {"power": "FRANCE", "tokenUsage": _token_usage(modelCallCount=1)},
            },
            {"type": "NARRATION", "payload": {"tokenUsage": _token_usage(modelCallCount=1)}},
            {"type": "BOARD_STATE", "payload": {"units": []}},
        ],
    )

    assert breakdown["total"] == {
        "logicalTurns": 5,
        "invocations": 8,
        "inputTokens": 5000,
        "outputTokens": 2500,
        "cacheReadInputTokens": 500,
        "cacheWriteInputTokens": 125,
        "costUsd": pytest.approx(5 * 0.000595),
        "unpricedLogicalTurns": 0,
    }
    assert set(breakdown["byPower"]) == {"FRANCE", "NARRATOR"}
    assert breakdown["byPower"]["FRANCE"]["logicalTurns"] == 4
    assert breakdown["byPower"]["NARRATOR"]["logicalTurns"] == 1
    assert breakdown["byPhase"]["1901-SPRING-MOVEMENT"]["logicalTurns"] == 5


@mock_aws
def test_get_game_spend_breakdown_counts_unpriced_models_without_guessing_cost(
    monkeypatch: Any,
) -> None:
    breakdown = _spend_breakdown_for(
        monkeypatch,
        [
            {
                "type": "ORDER_SUBMITTED",
                "payload": {"power": "FRANCE", "tokenUsage": _token_usage(modelId="unknown-model")},
            },
            {
                "type": "ORDER_SUBMITTED",
                "payload": {
                    "power": "GERMANY",
                    "tokenUsage": {k: v for k, v in _token_usage().items() if k != "modelId"},
                },
            },
        ],
    )

    assert breakdown["total"]["logicalTurns"] == 2
    assert breakdown["total"]["unpricedLogicalTurns"] == 2
    assert breakdown["total"]["costUsd"] == 0
    assert breakdown["total"]["inputTokens"] == 2000


@mock_aws
def test_get_game_spend_breakdown_ignores_frames_without_token_usage(monkeypatch: Any) -> None:
    breakdown = _spend_breakdown_for(
        monkeypatch,
        [{"type": "ORDER_SUBMITTED", "payload": {"power": "FRANCE", "usage": {"costUsd": 9}}}],
    )

    assert breakdown["total"]["logicalTurns"] == 0
    assert breakdown["byPower"] == {}


@mock_aws
def test_get_game_spend_breakdown_ignores_failure_only_catch_frames(monkeypatch: Any) -> None:
    breakdown = _spend_breakdown_for(
        monkeypatch,
        [
            {
                "type": "DEGRADED_EVENT",
                "payload": {
                    "power": "GERMANY",
                    "reason": "TIMEOUT",
                    "tokenUsage": {
                        "modelCallCount": 0,
                        "inputTokens": 0,
                        "outputTokens": 0,
                        "cacheReadInputTokens": 0,
                        "cacheWriteInputTokens": 0,
                        "failedCallCount": 5,
                    },
                },
            }
        ],
    )

    assert breakdown["total"]["logicalTurns"] == 0
    assert breakdown["total"]["unpricedLogicalTurns"] == 0
    assert breakdown["byPower"] == {}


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
    _frames_table(dynamodb)
    game_records = [("older", _ago(600)), ("newer", _ago(300))]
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
    _frames_table(dynamodb)
    for index in range(25):
        table.put_item(
            Item={
                "PK": f"GAME#{index:02d}",
                "SK": "META",
                "recordType": "GAME",
                "status": "RUNNING",
                "createdAt": _ago((25 - index) * 10),
                "createdBy": "user-1",
                "totalSpendUsd": Decimal("0"),
            }
        )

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
@pytest.mark.parametrize(
    "cursor",
    [
        "!!not-base64!!",
        base64.urlsafe_b64encode(b"[]").decode(),
        base64.urlsafe_b64encode(json.dumps({"PK": "GAME#a", "SK": "META"}).encode()).decode(),
    ],
)
def test_list_games_rejects_a_malformed_cursor(monkeypatch: Any, cursor: str) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    _games_table(dynamodb)
    _frames_table(dynamodb)

    response = list_games(
        {
            "queryStringParameters": {"cursor": cursor},
            "requestContext": {"authorizer": {"claims": _creator_claims()}},
        },
        None,
    )

    assert response["statusCode"] == 400
    assert json.loads(response["body"]) == {"message": "Invalid cursor"}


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
def test_get_game_caches_spend_breakdown_for_finished_games(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    games = _games_table(dynamodb)
    frames = _frames_table(dynamodb)
    games.put_item(
        Item={
            "PK": "GAME#abc",
            "SK": "META",
            "status": "COMPLETED",
            "resolvedConfig": {"map": "standard"},
            "totalSpendUsd": Decimal("0.3"),
            "createdAt": "2026-01-01T00:00:00+00:00",
            "createdBy": "user-1",
        }
    )
    frames.put_item(
        Item={
            "PK": "GAME#abc",
            "SK": "FRAME#00001",
            "type": "ORDER_SUBMITTED",
            "phase": "1901-SPRING-MOVEMENT",
            "timestamp": "2026-01-01T00:00:00+00:00",
            "payload": {"power": "FRANCE", "tokenUsage": _token_usage()},
        }
    )
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    monkeypatch.setenv("STATE_MACHINE_ARN", _STATE_MACHINE_ARN)
    event = {
        "pathParameters": {"gameId": "abc"},
        "requestContext": {"authorizer": {"claims": _creator_claims()}},
    }

    first = json.loads(get_game(event, None)["body"])["spendBreakdown"]
    assert first["total"]["inputTokens"] == 1000
    assert "spendBreakdownJson" in games.get_item(Key={"PK": "GAME#abc", "SK": "META"})["Item"]

    # Served from the cache: the frames are no longer needed to answer.
    frames.delete_item(Key={"PK": "GAME#abc", "SK": "FRAME#00001"})
    second = json.loads(get_game(event, None)["body"])["spendBreakdown"]
    assert second == first
    assert isinstance(second["total"]["invocations"], int)


@mock_aws
def test_get_game_does_not_cache_spend_breakdown_while_running(monkeypatch: Any) -> None:
    _spend_breakdown_for(monkeypatch, [])
    games = boto3.resource("dynamodb", region_name="eu-central-1").Table("games")
    assert "spendBreakdownJson" not in games.get_item(Key={"PK": "GAME#abc", "SK": "META"})["Item"]


@mock_aws
def test_get_frames_caps_page_size_and_returns_cursor(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    table = _frames_table(dynamodb)
    for sequence in range(1, 6):
        table.put_item(
            Item={
                "PK": "GAME#abc",
                "SK": f"FRAME#{sequence:05d}",
                "type": "BOARD_STATE",
                "phase": "S1901M",
                "timestamp": "2026-01-01T00:00:00+00:00",
                "payload": {},
            }
        )
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")

    def call(params: dict[str, str]) -> dict[str, Any]:
        response = get_frames(
            {
                "pathParameters": {"gameId": "abc"},
                "queryStringParameters": params,
                "requestContext": {"authorizer": {"claims": _viewer_claims()}},
            },
            None,
        )
        body: dict[str, Any] = json.loads(response["body"])
        return body

    page = call({"limit": "2"})
    assert [frame["sequence"] for frame in page["frames"]] == ["00001", "00002"]
    assert "nextCursor" in page
    assert len(call({"limit": "not-a-number"})["frames"]) == 5
    assert len(call({"limit": "0"})["frames"]) == 1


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
    stepfunctions_client.describe_execution.return_value = {"status": "RUNNING"}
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
        entry["provider"] for entry in load_catalog()
    }
    assert body["modelCatalog"] == load_catalog()
    assert any(
        entry["provider"] == "ollama-cloud"
        and entry["modelId"] == "mistral-large-4"
        and entry["displayName"] == "Mistral Large 4"
        for entry in body["modelCatalog"]
    )
