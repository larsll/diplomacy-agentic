from typing import Any
from unittest.mock import Mock

import pytest

from scripts.watch_game import _describe_line, watch


def test_describe_line_renders_each_frame_type() -> None:
    assert "PHASE: 1901-SPRING-MOVEMENT" in _describe_line(
        {"type": "BOARD_STATE", "payload": {"phase": "1901-SPRING-MOVEMENT"}}
    )
    assert "[FRANCE -> GERMANY] hi" in _describe_line(
        {"type": "MESSAGE", "payload": {"from": "FRANCE", "to": "GERMANY", "body": "hi"}}
    )
    assert "FRANCE submitted 2 order(s): BUILD A Paris; BUILD A Marseilles" in _describe_line(
        {
            "type": "ORDER_SUBMITTED",
            "payload": {
                "power": "FRANCE",
                "orders": [
                    {"type": "BUILD", "unitType": "ARMY", "location": "Paris"},
                    {"type": "BUILD", "unitType": "ARMY", "location": "Marseilles"},
                ],
            },
        }
    )
    assert "!! ELIMINATED: GERMANY" in _describe_line(
        {"type": "ELIMINATION", "payload": {"powers": ["GERMANY"]}}
    )
    assert "GAME END (TURN_LIMIT): winner(s) FRANCE" in _describe_line(
        {"type": "GAME_END", "payload": {"reason": "TURN_LIMIT", "winners": ["FRANCE"]}}
    )
    assert "BUDGET STOPPED ($0.11 of $0.1)" in _describe_line(
        {"type": "BUDGET_STOPPED", "payload": {"totalSpendUsd": 0.11, "maxSpendUsd": 0.1}}
    )
    assert "GAME ABORTED (IMMOBILIZED_POWER): FRANCE immobilized for 2 season(s)" in (
        _describe_line(
            {
                "type": "GAME_ABORTED",
                "payload": {
                    "reason": "IMMOBILIZED_POWER",
                    "power": "FRANCE",
                    "season": "1901-FALL",
                    "consecutiveSeasons": 2,
                },
            }
        )
    )


def _watch_with_pages(
    monkeypatch: pytest.MonkeyPatch, pages: list[list[dict[str, Any]]], statuses: list[str]
) -> tuple[list[dict[str, Any]], list[float]]:
    """Run ``watch`` against scripted query pages; return a snapshot of each query's arguments."""
    queries: list[dict[str, Any]] = []
    remaining = iter(pages)

    def query(**kwargs: Any) -> dict[str, Any]:
        queries.append({**kwargs, "ExpressionAttributeValues": dict(kwargs["ExpressionAttributeValues"])})
        return {"Items": next(remaining)}

    table = Mock()
    table.query.side_effect = query
    resource = Mock()
    resource.Table.return_value = table
    monkeypatch.setattr("scripts.watch_game.boto3.resource", Mock(return_value=resource))
    sleeps: list[float] = []
    monkeypatch.setattr("scripts.watch_game.time.sleep", sleeps.append)
    stepfunctions = Mock()
    stepfunctions.describe_execution.side_effect = [{"status": status} for status in statuses]

    watch("FramesTableName", "game-123", stepfunctions, "arn:execution", poll_interval=7)
    return queries, sleeps


def test_watch_resumes_after_the_last_seen_frame_and_prints_each_frame_once(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    first = {"SK": "FRAME#00001", "type": "BOARD_STATE", "payload": {"phase": "1901-SPRING"}}
    second = {"SK": "FRAME#00002", "type": "RESOLUTION", "payload": {}}
    third = {"SK": "FRAME#00003", "type": "ELIMINATION", "payload": {"powers": ["GERMANY"]}}
    pages = [[second, first], [], [third], []]

    queries, sleeps = _watch_with_pages(monkeypatch, pages, ["RUNNING", "RUNNING", "SUCCEEDED"])

    # Each poll asks only for frames after the newest one already printed.
    # The last query is the final drain once the execution has ended.
    assert [q["ExpressionAttributeValues"][":sk"] for q in queries] == [
        "#",
        "FRAME#00002",
        "FRAME#00002",
        "FRAME#00003",
    ]
    assert {q["ExpressionAttributeValues"][":pk"] for q in queries} == {"GAME#game-123"}
    assert sleeps == [7, 7]
    lines = capsys.readouterr().out.splitlines()
    # Frames print in sort-key order even when the page arrives unordered, and exactly once.
    frame_lines = [line.split("] ", 1)[1] for line in lines if "execution status" not in line]
    assert frame_lines == ["PHASE: 1901-SPRING", "  -- adjudicating --", "  !! ELIMINATED: GERMANY"]
    statuses = [line.split("] ", 1)[1] for line in lines if "execution status" in line]
    assert statuses == ["execution status=RUNNING", "execution status=SUCCEEDED"]


@pytest.mark.parametrize("terminal", ["SUCCEEDED", "FAILED", "TIMED_OUT", "ABORTED"])
def test_watch_stops_at_every_terminal_status(
    monkeypatch: pytest.MonkeyPatch, terminal: str
) -> None:
    queries, sleeps = _watch_with_pages(monkeypatch, [[], []], [terminal])

    assert len(queries) == 2  # one poll and the final drain
    assert sleeps == []


def test_watch_prints_frames_written_between_the_last_poll_and_the_terminal_status(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    game_end = {"SK": "FRAME#00002", "type": "GAME_END", "payload": {"reason": "TURN_LIMIT"}}
    first = {"SK": "FRAME#00001", "type": "BOARD_STATE", "payload": {"phase": "1901-SPRING"}}

    _watch_with_pages(monkeypatch, [[first], [game_end]], ["SUCCEEDED"])

    assert "GAME END" in capsys.readouterr().out


def test_watch_follows_query_pagination(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    frames = [
        {"SK": f"FRAME#{n:05d}", "type": "NARRATION", "payload": {"overview": f"o{n}"}}
        for n in (1, 2, 3)
    ]
    responses = iter(
        [
            {"Items": frames[:2], "LastEvaluatedKey": {"SK": "FRAME#00002"}},
            {"Items": frames[2:]},
            {"Items": []},
        ]
    )
    queries: list[dict[str, Any]] = []

    def query(**kwargs: Any) -> dict[str, Any]:
        queries.append(dict(kwargs))
        return next(responses)

    table = Mock()
    table.query.side_effect = query
    resource = Mock()
    resource.Table.return_value = table
    monkeypatch.setattr("scripts.watch_game.boto3.resource", Mock(return_value=resource))
    stepfunctions = Mock()
    stepfunctions.describe_execution.return_value = {"status": "SUCCEEDED"}

    watch("FramesTableName", "game-123", stepfunctions, "arn:execution", poll_interval=1)

    out = capsys.readouterr().out
    assert all(f"o{n}" in out for n in (1, 2, 3))
    assert queries[1]["ExclusiveStartKey"] == {"SK": "FRAME#00002"}
