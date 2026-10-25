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


def test_watch_polls_frames_and_stops_at_terminal_execution_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = Mock()
    table.query.side_effect = [
        {"Items": [{"SK": "FRAME#00001", "type": "BOARD_STATE", "payload": {"phase": "1901"}}]},
        {"Items": []},
    ]
    resource = Mock()
    resource.Table.return_value = table
    monkeypatch.setattr("scripts.watch_game.boto3.resource", Mock(return_value=resource))
    monkeypatch.setattr("scripts.watch_game.time.sleep", lambda _seconds: None)

    stepfunctions = Mock()
    stepfunctions.describe_execution.side_effect = [
        {"status": "RUNNING"},
        {"status": "SUCCEEDED"},
    ]

    watch("FramesTableName", "game-123", stepfunctions, "arn:execution", poll_interval=1)

    assert table.query.call_count == 2
    assert stepfunctions.describe_execution.call_count == 2
