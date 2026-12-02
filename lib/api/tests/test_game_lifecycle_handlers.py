"""Abort, delete and frame-paging behaviour of the game lifecycle handlers."""

from __future__ import annotations

import base64
import json
from decimal import Decimal
from typing import Any
from unittest.mock import Mock, patch

import pytest
from botocore.exceptions import ClientError

from api.abort_game import lambda_handler as abort_game
from api.delete_game import lambda_handler as delete_game
from api.get_frames import lambda_handler as get_frames
from orchestration.frame_writer import write_frame

_ARN = "arn:aws:states:eu-central-1:111111111111:stateMachine:x"
_CREATOR = {"sub": "user-1", "cognito:groups": ["GameCreators"]}
_VIEWER = {"sub": "user-1", "cognito:groups": ["GameViewers"]}


def _put_game(table: Any, status: str, game_id: str = "abc", created_by: str = "user-1") -> None:
    table.put_item(
        Item={
            "PK": f"GAME#{game_id}",
            "SK": "META",
            "recordType": "GAME",
            "status": status,
            "createdAt": "2026-01-01T00:00:00+00:00",
            "createdBy": created_by,
            "totalSpendUsd": Decimal("0"),
        }
    )


def _put_frame(
    table: Any, sequence: int, game_id: str = "abc", payload: dict[str, Any] | None = None
) -> None:
    table.put_item(
        Item={
            "PK": f"GAME#{game_id}",
            "SK": f"FRAME#{sequence:05d}",
            "type": "BOARD_STATE",
            "phase": "1901-SPRING-MOVEMENT",
            "timestamp": "2026-01-01T00:00:00+00:00",
            "payload": payload or {},
        }
    )


def _item(table: Any, game_id: str = "abc") -> dict[str, Any] | None:
    item: dict[str, Any] | None = table.get_item(Key={"PK": f"GAME#{game_id}", "SK": "META"}).get(
        "Item"
    )
    return item


def _execution(status: str = "RUNNING") -> Mock:
    stepfunctions = Mock()
    stepfunctions.describe_execution.return_value = {"status": status}
    return stepfunctions


def _missing_execution() -> Mock:
    stepfunctions = Mock()
    error = ClientError({"Error": {"Code": "ExecutionDoesNotExist"}}, "DescribeExecution")
    stepfunctions.describe_execution.side_effect = error
    stepfunctions.stop_execution.side_effect = error
    return stepfunctions


def _abort(stepfunctions: Mock) -> dict[str, Any]:
    with patch("api.abort_game.boto3.client", return_value=stepfunctions):
        return abort_game(
            {
                "pathParameters": {"gameId": "abc"},
                "requestContext": {"authorizer": {"claims": _CREATOR}},
            },
            None,
        )


def test_abort_stops_the_execution_and_finalizes_the_game(deployed_tables: Any) -> None:
    games, frames = deployed_tables
    _put_game(games, "RUNNING")
    write_frame(
        "abc",
        {
            "type": "BOARD_STATE",
            "phase": "1901-SPRING-MOVEMENT",
            "timestamp": "2026-01-01T00:00:00Z",
            "payload": {},
        },
    )
    stepfunctions = _execution()

    response = _abort(stepfunctions)

    assert response["statusCode"] == 200
    assert json.loads(response["body"]) == {"gameId": "abc", "status": "ABORTED"}
    stepfunctions.stop_execution.assert_called_once_with(
        executionArn="arn:aws:states:eu-central-1:111111111111:execution:x:abc",
        cause="Manually aborted via API.",
    )
    stored = _item(games)
    assert stored is not None
    assert stored["status"] == "ABORTED"
    assert stored["stats"]["endReason"] == "ABORTED"
    assert stored["stats"]["frameCount"] == 2
    aborted_frame = frames.get_item(Key={"PK": "GAME#abc", "SK": "FRAME#00002"})["Item"]
    assert aborted_frame["type"] == "ABORTED"
    assert aborted_frame["payload"] == {"reason": "Manually aborted via API."}


def test_abort_stops_a_hung_game(deployed_tables: Any) -> None:
    games, _ = deployed_tables
    _put_game(games, "RUNNING")
    stepfunctions = _execution()

    response = _abort(stepfunctions)

    assert response["statusCode"] == 200
    stepfunctions.stop_execution.assert_called_once()
    stored = _item(games)
    assert stored is not None
    assert stored["status"] == "ABORTED"


def test_abort_of_a_game_that_finished_on_its_own_does_not_abort_it(deployed_tables: Any) -> None:
    games, frames = deployed_tables
    _put_game(games, "RUNNING")
    write_frame(
        "abc",
        {
            "type": "GAME_END",
            "phase": "1903-FALL-RETREAT",
            "timestamp": "2026-01-01T00:00:00Z",
            "payload": {"reason": "SOLO_VICTORY"},
        },
    )
    stepfunctions = _execution("SUCCEEDED")

    response = _abort(stepfunctions)

    assert response["statusCode"] == 409
    assert "COMPLETED" in json.loads(response["body"])["message"]
    stepfunctions.stop_execution.assert_not_called()
    stored = _item(games)
    assert stored is not None
    assert (stored["status"], stored["stats"]["endReason"]) == ("COMPLETED", "SOLO_VICTORY")
    assert [item["type"] for item in frames.scan()["Items"]] == ["GAME_END"]


def test_a_retried_abort_completes_without_a_second_aborted_frame(deployed_tables: Any) -> None:
    games, frames = deployed_tables
    _put_game(games, "RUNNING")
    with (
        patch("api.abort_game.finalize_game", side_effect=RuntimeError("DynamoDB down")),
        pytest.raises(RuntimeError),
    ):
        _abort(_execution())
    interrupted = _item(games)
    assert interrupted is not None
    assert interrupted["status"] == "RUNNING"

    # The execution was stopped by the first attempt, so the retry sees it as ABORTED.
    response = _abort(_execution("ABORTED"))

    assert response["statusCode"] == 409
    stored = _item(games)
    assert stored is not None
    assert (stored["status"], stored["stats"]["endReason"]) == ("ABORTED", "ABORTED")
    assert [item["type"] for item in frames.scan()["Items"]] == ["ABORTED"]


def test_an_abort_that_lost_the_race_to_another_terminal_status_is_a_409(
    deployed_tables: Any,
) -> None:
    games, _ = deployed_tables
    _put_game(games, "RUNNING")

    def budget_stop_wins(game_id: str, status: str) -> bool:
        games.update_item(
            Key={"PK": f"GAME#{game_id}", "SK": "META"},
            UpdateExpression="SET #status = :stopped",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={":stopped": "BUDGET_STOPPED"},
        )
        return False

    with patch("api.abort_game.finalize_game", side_effect=budget_stop_wins):
        response = _abort(_execution())

    assert response["statusCode"] == 409
    stored = _item(games)
    assert stored is not None
    assert stored["status"] == "BUDGET_STOPPED"


def test_abort_of_a_game_without_an_execution_marks_it_failed(deployed_tables: Any) -> None:
    games, _ = deployed_tables
    _put_game(games, "RUNNING")
    stepfunctions = _missing_execution()

    response = _abort(stepfunctions)

    assert response["statusCode"] == 409
    stored = _item(games)
    assert stored is not None
    assert stored["status"] == "FAILED"


def test_abort_of_an_unknown_game_is_a_404_that_stops_nothing(deployed_tables: Any) -> None:
    stepfunctions = Mock()

    response = _abort(stepfunctions)

    assert response["statusCode"] == 404
    assert "abc" in json.loads(response["body"])["message"]
    stepfunctions.stop_execution.assert_not_called()


@pytest.mark.parametrize("status", ["COMPLETED", "FAILED", "ABORTED", "BUDGET_STOPPED"])
def test_abort_of_a_finished_game_is_a_409_that_changes_nothing(
    deployed_tables: Any, status: str
) -> None:
    games, frames = deployed_tables
    _put_game(games, status)
    stepfunctions = Mock()

    response = _abort(stepfunctions)

    assert response["statusCode"] == 409
    stepfunctions.stop_execution.assert_not_called()
    stored = _item(games)
    assert stored is not None
    assert stored["status"] == status
    assert frames.scan()["Items"] == []


def _delete(stepfunctions: Mock | None = None, sub: str = "user-1") -> dict[str, Any]:
    with patch("api.delete_game.boto3.client", return_value=stepfunctions or Mock()):
        return delete_game(
            {
                "pathParameters": {"gameId": "abc"},
                "requestContext": {
                    "authorizer": {"claims": {"sub": sub, "cognito:groups": ["GameCreators"]}}
                },
            },
            None,
        )


def test_delete_removes_only_the_requested_game(deployed_tables: Any) -> None:
    games, frames = deployed_tables
    _put_game(games, "COMPLETED")
    _put_game(games, "COMPLETED", game_id="other")
    for sequence in (1, 2):
        _put_frame(frames, sequence)
        _put_frame(frames, sequence, game_id="other")

    response = _delete()

    assert response["statusCode"] == 200
    assert json.loads(response["body"]) == {"gameId": "abc", "deleted": True, "deletedFrames": 2}
    assert _item(games) is None
    assert _item(games, "other") is not None
    remaining = [item["PK"] for item in frames.scan()["Items"]]
    assert remaining == ["GAME#other", "GAME#other"]


def test_delete_removes_frames_spanning_several_query_pages(deployed_tables: Any) -> None:
    games, frames = deployed_tables
    _put_game(games, "COMPLETED")
    # DynamoDB returns at most 1 MB per query, so ~3 MB of frames needs several pages.
    big_payload = {"text": "x" * 300_000}
    for sequence in range(1, 11):
        _put_frame(frames, sequence, payload=big_payload)

    response = _delete()

    assert json.loads(response["body"])["deletedFrames"] == 10
    assert frames.scan()["Items"] == []


def test_delete_of_a_running_game_whose_execution_finished_is_allowed(
    deployed_tables: Any,
) -> None:
    games, frames = deployed_tables
    _put_game(games, "RUNNING")
    _put_frame(frames, 1)
    stepfunctions = Mock()
    stepfunctions.describe_execution.return_value = {"status": "SUCCEEDED"}

    response = _delete(stepfunctions)

    assert response["statusCode"] == 200
    assert _item(games) is None
    assert frames.scan()["Items"] == []


def test_delete_stops_a_hung_game_before_removing_it(deployed_tables: Any) -> None:
    games, frames = deployed_tables
    _put_game(games, "RUNNING")
    _put_frame(frames, 1)
    stepfunctions = _execution()

    response = _delete(stepfunctions)

    assert response["statusCode"] == 200
    stepfunctions.stop_execution.assert_called_once()
    assert _item(games) is None
    assert frames.scan()["Items"] == []


def test_delete_of_a_game_without_an_execution_is_allowed(deployed_tables: Any) -> None:
    games, _ = deployed_tables
    _put_game(games, "RUNNING")

    response = _delete(_missing_execution())

    assert response["statusCode"] == 200
    assert _item(games) is None


def test_delete_removes_the_counter_and_usage_items_too(deployed_tables: Any) -> None:
    games, frames = deployed_tables
    _put_game(games, "COMPLETED")
    _put_game(games, "COMPLETED", game_id="other")
    for game_id in ("abc", "other"):
        for sort_key in ("SEQ", "USAGE#invocation:1", "USAGE#invocation:2"):
            games.put_item(Item={"PK": f"GAME#{game_id}", "SK": sort_key})
    _put_frame(frames, 1)

    assert _delete()["statusCode"] == 200

    assert [item["SK"] for item in games.scan()["Items"] if item["PK"] == "GAME#abc"] == []
    assert len([item for item in games.scan()["Items"] if item["PK"] == "GAME#other"]) == 4


def test_a_delete_that_fails_midway_can_be_retried(deployed_tables: Any) -> None:
    games, frames = deployed_tables
    _put_game(games, "COMPLETED")
    games.put_item(Item={"PK": "GAME#abc", "SK": "USAGE#invocation:1"})
    for sequence in (1, 2, 3):
        _put_frame(frames, sequence)

    with (
        patch("api.delete_game._delete_partition", side_effect=RuntimeError("throttled")),
        pytest.raises(RuntimeError),
    ):
        _delete()
    assert _item(games) is not None
    assert len(frames.scan()["Items"]) == 3

    response = _delete()

    assert response["statusCode"] == 200
    assert json.loads(response["body"])["deletedFrames"] == 3
    assert games.scan()["Items"] == []
    assert frames.scan()["Items"] == []


def test_delete_of_a_game_owned_by_someone_else_is_forbidden(deployed_tables: Any) -> None:
    games, frames = deployed_tables
    _put_game(games, "COMPLETED", created_by="someone-else")
    _put_frame(frames, 1)

    response = _delete(sub="user-1")

    assert response["statusCode"] == 403
    assert _item(games) is not None
    assert len(frames.scan()["Items"]) == 1


def _frames_page(params: dict[str, str] | None, game_id: str = "abc") -> dict[str, Any]:
    response = get_frames(
        {
            "pathParameters": {"gameId": game_id},
            "queryStringParameters": params,
            "requestContext": {"authorizer": {"claims": _VIEWER}},
        },
        None,
    )
    assert response["statusCode"] == 200
    body: dict[str, Any] = json.loads(response["body"])
    return body


def test_following_the_cursor_returns_every_frame_exactly_once(deployed_tables: Any) -> None:
    _, frames = deployed_tables
    for sequence in range(1, 6):
        _put_frame(frames, sequence)
    _put_frame(frames, 1, game_id="other")

    sequences: list[str] = []
    params: dict[str, str] | None = {"limit": "2"}
    pages = 0
    while params is not None:
        page = _frames_page(params)
        sequences += [frame["sequence"] for frame in page["frames"]]
        pages += 1
        assert pages <= 5, "the cursor did not advance"
        params = {"limit": "2", "cursor": page["nextCursor"]} if "nextCursor" in page else None

    assert sequences == ["00001", "00002", "00003", "00004", "00005"]
    assert pages == 3


@pytest.mark.parametrize(
    "cursor",
    [
        "!!not-base64!!",
        base64.urlsafe_b64encode(b"not json").decode(),
        base64.urlsafe_b64encode(b"[]").decode(),
        base64.urlsafe_b64encode(json.dumps({"bogus": "x"}).encode()).decode(),
        # A well-formed key that belongs to another game's frames.
        base64.urlsafe_b64encode(
            json.dumps({"PK": "GAME#other", "SK": "FRAME#00001"}).encode()
        ).decode(),
    ],
)
def test_a_malformed_frames_cursor_is_a_bad_request(deployed_tables: Any, cursor: str) -> None:
    response = get_frames(
        {
            "pathParameters": {"gameId": "abc"},
            "queryStringParameters": {"cursor": cursor},
            "requestContext": {"authorizer": {"claims": _VIEWER}},
        },
        None,
    )

    assert response["statusCode"] == 400
    assert json.loads(response["body"]) == {"message": "Invalid cursor"}


def test_frames_expose_their_fields_and_serialize_decimals(deployed_tables: Any) -> None:
    _, frames = deployed_tables
    _put_frame(frames, 1, payload={"cost": Decimal("0.25"), "count": Decimal("3")})

    frame = _frames_page(None)["frames"][0]

    assert frame == {
        "sequence": "00001",
        "type": "BOARD_STATE",
        "phase": "1901-SPRING-MOVEMENT",
        "timestamp": "2026-01-01T00:00:00+00:00",
        "payload": {"cost": 0.25, "count": 3.0},
    }


def test_a_game_without_frames_returns_an_empty_page(deployed_tables: Any) -> None:
    assert _frames_page(None) == {"frames": []}
