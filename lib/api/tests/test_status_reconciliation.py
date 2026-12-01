"""Status reconciliation: a stored RUNNING game is resolved against Step Functions on read."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import Mock, patch

import pytest
from botocore.exceptions import ClientError

from api.get_game import lambda_handler as get_game
from api.list_games import lambda_handler as list_games
from api.step_functions import _is_stalled, reconcile_status

_STATE_MACHINE_ARN = "arn:aws:states:eu-central-1:111111111111:stateMachine:x"
_CREATOR = {"sub": "user-1", "cognito:groups": ["GameCreators"]}


def _ago(seconds: float) -> str:
    return (datetime.now(UTC) - timedelta(seconds=seconds)).isoformat()


def _put_game(table: Any, status: str, created_at: str, game_id: str = "abc") -> None:
    table.put_item(
        Item={
            "PK": f"GAME#{game_id}",
            "SK": "META",
            "recordType": "GAME",
            "status": status,
            "resolvedConfig": {"map": "standard"},
            "totalSpendUsd": Decimal("0"),
            "createdAt": created_at,
            "createdBy": "user-1",
        }
    )


def _put_frame(table: Any, timestamp: str, sequence: int = 1) -> None:
    table.put_item(
        Item={
            "PK": "GAME#abc",
            "SK": f"FRAME#{sequence:05d}",
            "type": "ORDER_SUBMITTED",
            "phase": "1901-SPRING-MOVEMENT",
            "timestamp": timestamp,
        }
    )


def _stored(table: Any) -> dict[str, Any]:
    item: dict[str, Any] = table.get_item(Key={"PK": "GAME#abc", "SK": "META"})["Item"]
    return item


def _stepfunctions(status: str) -> Mock:
    stub = Mock()
    stub.describe_execution.return_value = {"status": status}
    return stub


def _read_with_get_game(stepfunctions: Mock) -> dict[str, Any]:
    with patch("api.get_game.boto3.client", return_value=stepfunctions):
        response = get_game(
            {
                "pathParameters": {"gameId": "abc"},
                "requestContext": {"authorizer": {"claims": _CREATOR}},
            },
            None,
        )
    body: dict[str, Any] = json.loads(response["body"])
    return body


def _read_with_list_games(stepfunctions: Mock) -> dict[str, Any]:
    with patch("api.list_games.boto3.client", return_value=stepfunctions):
        response = list_games(
            {"requestContext": {"authorizer": {"claims": _CREATOR}}},
            None,
        )
    game: dict[str, Any] = json.loads(response["body"])["games"][0]
    return game


# Both read paths reconcile independently, so every scenario runs against each.
_readers = pytest.mark.parametrize(
    "read",
    [_read_with_get_game, _read_with_list_games],
    ids=["get_game", "list_games"],
)

Reader = Callable[[Mock], dict[str, Any]]


@pytest.mark.parametrize(
    ("execution_status", "expected"),
    [
        ("SUCCEEDED", "COMPLETED"),
        ("FAILED", "FAILED"),
        ("TIMED_OUT", "FAILED"),
        ("ABORTED", "ABORTED"),
    ],
)
def test_terminal_execution_status_maps_to_game_status(
    execution_status: str, expected: str
) -> None:
    stepfunctions = _stepfunctions(execution_status)
    on_terminal = Mock()

    status = reconcile_status(
        stepfunctions, _STATE_MACHINE_ARN, "abc", "RUNNING", on_terminal=on_terminal
    )

    assert status == expected
    on_terminal.assert_called_once_with("abc", expected)
    stepfunctions.describe_execution.assert_called_once_with(
        executionArn="arn:aws:states:eu-central-1:111111111111:execution:x:abc"
    )


@pytest.mark.parametrize("stored", ["COMPLETED", "FAILED", "ABORTED", "BUDGET_STOPPED"])
def test_only_a_stored_running_game_is_reconciled(stored: str) -> None:
    stepfunctions = _stepfunctions("SUCCEEDED")
    on_terminal = Mock()

    status = reconcile_status(
        stepfunctions, _STATE_MACHINE_ARN, "abc", stored, on_terminal=on_terminal
    )

    assert status == stored
    stepfunctions.describe_execution.assert_not_called()
    on_terminal.assert_not_called()


@_readers
def test_a_game_with_recent_activity_stays_running(deployed_tables: Any, read: Reader) -> None:
    games, frames = deployed_tables
    _put_game(games, "RUNNING", _ago(7200))
    _put_frame(frames, _ago(60))

    game = read(_stepfunctions("RUNNING"))

    assert game["status"] == "RUNNING"
    assert _stored(games)["status"] == "RUNNING"


@_readers
def test_a_new_game_without_frames_stays_running(deployed_tables: Any, read: Reader) -> None:
    games, _ = deployed_tables
    _put_game(games, "RUNNING", _ago(60))

    assert read(_stepfunctions("RUNNING"))["status"] == "RUNNING"


@_readers
def test_a_silent_game_is_reported_hung_but_stays_running_in_storage(
    deployed_tables: Any, read: Reader
) -> None:
    games, _ = deployed_tables
    _put_game(games, "RUNNING", _ago(7200))

    game = read(_stepfunctions("RUNNING"))

    assert game["status"] == "HUNG"
    stored = _stored(games)
    assert stored["status"] == "RUNNING"
    assert "stats" not in stored


@_readers
def test_a_game_whose_last_frame_is_old_is_hung(deployed_tables: Any, read: Reader) -> None:
    games, frames = deployed_tables
    _put_game(games, "RUNNING", _ago(86400))
    _put_frame(frames, _ago(7200))

    game = read(_stepfunctions("RUNNING"))

    assert game["status"] == "HUNG"
    assert _stored(games)["status"] == "RUNNING"


@_readers
def test_a_hung_game_that_later_finishes_reconciles_to_its_final_status(
    deployed_tables: Any, read: Reader
) -> None:
    games, frames = deployed_tables
    _put_game(games, "RUNNING", _ago(86400))
    _put_frame(frames, _ago(7200))
    assert read(_stepfunctions("RUNNING"))["status"] == "HUNG"

    game = read(_stepfunctions("SUCCEEDED"))

    assert game["status"] == "COMPLETED"
    stored = _stored(games)
    assert (stored["status"], stored["stats"]["endReason"]) == ("COMPLETED", "COMPLETED")


@_readers
def test_a_legacy_stored_hung_game_is_reconciled_and_upgraded(
    deployed_tables: Any, read: Reader
) -> None:
    games, frames = deployed_tables
    _put_game(games, "HUNG", _ago(86400))
    games.update_item(
        Key={"PK": "GAME#abc", "SK": "META"},
        UpdateExpression="SET stats = :stats",
        ExpressionAttributeValues={":stats": {"frameCount": 0, "endReason": "HUNG"}},
    )
    _put_frame(frames, _ago(7200))

    game = read(_stepfunctions("SUCCEEDED"))

    assert game["status"] == "COMPLETED"
    stored = _stored(games)
    assert (stored["status"], stored["stats"]["endReason"]) == ("COMPLETED", "COMPLETED")


@_readers
def test_a_read_never_overwrites_a_status_set_in_the_meantime(
    deployed_tables: Any, read: Reader
) -> None:
    games, _ = deployed_tables
    _put_game(games, "RUNNING", _ago(600))
    stepfunctions = Mock()

    def budget_stop_lands_first(**_: Any) -> dict[str, str]:
        games.update_item(
            Key={"PK": "GAME#abc", "SK": "META"},
            UpdateExpression="SET #status = :stopped",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={":stopped": "BUDGET_STOPPED"},
        )
        return {"status": "SUCCEEDED"}

    stepfunctions.describe_execution.side_effect = budget_stop_lands_first

    game = read(stepfunctions)

    assert game["status"] == "BUDGET_STOPPED"
    assert _stored(games)["status"] == "BUDGET_STOPPED"


def _missing_execution() -> Mock:
    stub = Mock()
    stub.describe_execution.side_effect = ClientError(
        {"Error": {"Code": "ExecutionDoesNotExist"}}, "DescribeExecution"
    )
    return stub


@_readers
def test_a_game_whose_execution_never_started_is_failed(deployed_tables: Any, read: Reader) -> None:
    games, _ = deployed_tables
    _put_game(games, "RUNNING", _ago(600))

    game = read(_missing_execution())

    assert game["status"] == "FAILED"
    assert _stored(games)["status"] == "FAILED"


@_readers
def test_a_game_that_is_still_being_started_is_not_failed(
    deployed_tables: Any, read: Reader
) -> None:
    games, _ = deployed_tables
    _put_game(games, "RUNNING", _ago(5))

    game = read(_missing_execution())

    assert game["status"] == "RUNNING"
    assert _stored(games)["status"] == "RUNNING"


@_readers
def test_other_step_functions_errors_are_not_swallowed(deployed_tables: Any, read: Reader) -> None:
    games, _ = deployed_tables
    _put_game(games, "RUNNING", _ago(600))
    stub = Mock()
    stub.describe_execution.side_effect = ClientError(
        {"Error": {"Code": "ThrottlingException"}}, "DescribeExecution"
    )

    if read is _read_with_get_game:
        with pytest.raises(ClientError):
            read(stub)
    else:
        # One game's error must not fail the page; it is listed with its stored status.
        assert read(stub)["status"] == "RUNNING"


@_readers
@pytest.mark.parametrize(
    ("execution_status", "expected"),
    [("SUCCEEDED", "COMPLETED"), ("FAILED", "FAILED"), ("ABORTED", "ABORTED")],
)
def test_a_finished_execution_is_persisted_with_stats(
    deployed_tables: Any, read: Reader, execution_status: str, expected: str
) -> None:
    games, frames = deployed_tables
    _put_game(games, "RUNNING", _ago(600))
    _put_frame(frames, _ago(300))

    game = read(_stepfunctions(execution_status))

    assert game["status"] == expected
    stored = _stored(games)
    assert stored["status"] == expected
    assert stored["stats"]["endReason"] == expected


@_readers
def test_a_finished_execution_without_frames_still_updates_the_status(
    deployed_tables: Any, read: Reader
) -> None:
    games, _ = deployed_tables
    _put_game(games, "RUNNING", _ago(600))

    game = read(_stepfunctions("FAILED"))

    assert game["status"] == "FAILED"
    assert _stored(games)["status"] == "FAILED"


@_readers
def test_a_terminal_game_is_not_checked_against_step_functions(
    deployed_tables: Any, read: Reader
) -> None:
    games, _ = deployed_tables
    _put_game(games, "COMPLETED", _ago(600))
    stepfunctions = _stepfunctions("FAILED")

    game = read(stepfunctions)

    assert game["status"] == "COMPLETED"
    stepfunctions.describe_execution.assert_not_called()
    assert _stored(games)["status"] == "COMPLETED"


def test_one_failing_game_does_not_fail_the_list_page(deployed_tables: Any) -> None:
    games, _ = deployed_tables
    _put_game(games, "RUNNING", _ago(600), game_id="bad")
    _put_game(games, "COMPLETED", _ago(600), game_id="good")
    stub = Mock()
    stub.describe_execution.side_effect = ClientError(
        {"Error": {"Code": "ThrottlingException"}}, "DescribeExecution"
    )

    with patch("api.list_games.boto3.client", return_value=stub):
        response = list_games({"requestContext": {"authorizer": {"claims": _CREATOR}}}, None)

    listed = {game["gameId"]: game["status"] for game in json.loads(response["body"])["games"]}
    assert listed == {"bad": "RUNNING", "good": "COMPLETED"}


@pytest.mark.parametrize(
    ("threshold", "idle_seconds", "stalled"),
    [("3600", 3500, False), ("3600", 3700, True), ("60", 120, True), ("60", 30, False)],
)
def test_stall_threshold_is_configurable(
    deployed_tables: Any,
    monkeypatch: pytest.MonkeyPatch,
    threshold: str,
    idle_seconds: int,
    stalled: bool,
) -> None:
    games, _ = deployed_tables
    _put_game(games, "RUNNING", _ago(idle_seconds))
    monkeypatch.setenv("HUNG_AFTER_SECONDS", threshold)

    assert _is_stalled("abc") is stalled


def test_stall_threshold_defaults_to_one_hour(
    deployed_tables: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    games, _ = deployed_tables
    monkeypatch.delenv("HUNG_AFTER_SECONDS")
    _put_game(games, "RUNNING", _ago(3500))
    assert _is_stalled("abc") is False
    _put_game(games, "RUNNING", _ago(3700))
    assert _is_stalled("abc") is True


def test_a_zulu_suffixed_timestamp_is_understood(deployed_tables: Any) -> None:
    games, _ = deployed_tables
    old = (datetime.now(UTC) - timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    _put_game(games, "RUNNING", old)

    assert _is_stalled("abc") is True


@pytest.mark.parametrize("threshold", ["not-a-number", ""])
def test_an_unparseable_threshold_never_marks_a_game_hung(
    deployed_tables: Any, monkeypatch: pytest.MonkeyPatch, threshold: str
) -> None:
    games, _ = deployed_tables
    _put_game(games, "RUNNING", _ago(86400))
    monkeypatch.setenv("HUNG_AFTER_SECONDS", threshold)

    assert _is_stalled("abc") is False


def test_an_unparseable_activity_timestamp_never_marks_a_game_hung(deployed_tables: Any) -> None:
    games, _ = deployed_tables
    _put_game(games, "RUNNING", "yesterday")

    assert _is_stalled("abc") is False


def test_a_missing_game_is_not_stalled(deployed_tables: Any) -> None:
    assert _is_stalled("unknown") is False
