"""``GET /games`` query-string filters (applied in memory after status reconciliation)."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any
from unittest.mock import Mock, patch

import pytest

from api.list_games import lambda_handler as list_games

_CREATOR = {"sub": "user-1", "cognito:groups": ["GameCreators"]}

# (gameId, status, endReason, createdAt, turnCount, frameCount, totalSpendUsd)
_GAMES = [
    ("a", "COMPLETED", "COMPLETED", "2026-01-01T00:00:00+00:00", 2, 10, "1.0"),
    ("b", "FAILED", "FAILED", "2026-01-02T00:00:00+00:00", 5, 50, "2.5"),
    ("c", "ABORTED", "ABORTED", "2026-01-03T00:00:00+00:00", 8, 100, "5.0"),
    ("d", "COMPLETED", "VICTORY", "2026-01-04T00:00:00+00:00", 10, 200, "10.0"),
]


def _put_games(table: Any) -> None:
    for game_id, status, end_reason, created_at, turns, frames, spend in _GAMES:
        table.put_item(
            Item={
                "PK": f"GAME#{game_id}",
                "SK": "META",
                "recordType": "GAME",
                "status": status,
                "createdAt": created_at,
                "createdBy": "user-1",
                "totalSpendUsd": Decimal(spend),
                "stats": {
                    "endReason": end_reason,
                    "turnCount": Decimal(turns),
                    "frameCount": Decimal(frames),
                },
            }
        )


def _list(params: dict[str, str] | None) -> list[str]:
    stepfunctions = Mock()
    with patch("api.list_games.boto3.client", return_value=stepfunctions):
        response = list_games(
            {
                "queryStringParameters": params,
                "requestContext": {"authorizer": {"claims": _CREATOR}},
            },
            None,
        )
    assert response["statusCode"] == 200
    # Only stored-RUNNING games are reconciled, so these fixtures never reach Step Functions.
    stepfunctions.describe_execution.assert_not_called()
    return [game["gameId"] for game in json.loads(response["body"])["games"]]


def test_without_filters_every_game_is_listed_newest_first(deployed_tables: Any) -> None:
    games, _ = deployed_tables
    _put_games(games)

    assert _list(None) == ["d", "c", "b", "a"]
    assert _list({}) == ["d", "c", "b", "a"]


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"status": "COMPLETED"}, ["d", "a"]),
        ({"status": "ABORTED"}, ["c"]),
        ({"status": "RUNNING"}, []),
        ({"endReason": "VICTORY"}, ["d"]),
        ({"endReason": "COMPLETED"}, ["a"]),
        ({"createdFrom": "2026-01-03T00:00:00+00:00"}, ["d", "c"]),
        ({"createdFrom": "2026-01-03T00:00:01+00:00"}, ["d"]),
        ({"createdTo": "2026-01-02T00:00:00+00:00"}, ["b", "a"]),
        ({"createdTo": "2026-01-01T23:59:59+00:00"}, ["a"]),
        ({"minTurns": "5"}, ["d", "c", "b"]),
        ({"minTurns": "5.5"}, ["d", "c"]),
        ({"maxTurns": "5"}, ["b", "a"]),
        ({"maxTurns": "4"}, ["a"]),
        ({"minFrames": "50"}, ["d", "c", "b"]),
        ({"minFrames": "51"}, ["d", "c"]),
        ({"minSpendUsd": "2.5"}, ["d", "c", "b"]),
        ({"minSpendUsd": "2.51"}, ["d", "c"]),
        ({"maxSpendUsd": "2.5"}, ["b", "a"]),
        ({"maxSpendUsd": "2.49"}, ["a"]),
    ],
    ids=lambda value: json.dumps(value) if isinstance(value, dict) else "",
)
def test_each_filter_keeps_exactly_the_matching_games(
    deployed_tables: Any, params: dict[str, str], expected: list[str]
) -> None:
    games, _ = deployed_tables
    _put_games(games)

    assert _list(params) == expected


def test_filters_combine_with_and(deployed_tables: Any) -> None:
    games, _ = deployed_tables
    _put_games(games)

    assert _list({"status": "COMPLETED", "minTurns": "3"}) == ["d"]
    assert _list({"createdFrom": "2026-01-02T00:00:00+00:00", "maxSpendUsd": "5"}) == ["c", "b"]
    assert _list({"status": "FAILED", "endReason": "VICTORY"}) == []


@pytest.mark.parametrize("params", [{"status": ""}, {"minTurns": ""}, {"unknown": "x"}])
def test_empty_and_unknown_parameters_do_not_filter(
    deployed_tables: Any, params: dict[str, str]
) -> None:
    games, _ = deployed_tables
    _put_games(games)

    assert _list(params) == ["d", "c", "b", "a"]


def test_status_filter_applies_to_the_reconciled_status(deployed_tables: Any) -> None:
    games, _ = deployed_tables
    games.put_item(
        Item={
            "PK": "GAME#r",
            "SK": "META",
            "recordType": "GAME",
            "status": "RUNNING",
            "createdAt": "2026-02-01T00:00:00+00:00",
            "createdBy": "user-1",
            "totalSpendUsd": Decimal("0"),
        }
    )
    stepfunctions = Mock()
    stepfunctions.describe_execution.return_value = {"status": "SUCCEEDED"}

    def list_with(status: str) -> list[str]:
        with patch("api.list_games.boto3.client", return_value=stepfunctions):
            response = list_games(
                {
                    "queryStringParameters": {"status": status},
                    "requestContext": {"authorizer": {"claims": _CREATOR}},
                },
                None,
            )
        return [game["gameId"] for game in json.loads(response["body"])["games"]]

    assert list_with("COMPLETED") == ["r"]
    assert list_with("RUNNING") == []
