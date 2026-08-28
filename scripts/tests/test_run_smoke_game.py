from unittest.mock import Mock

import pytest

from scripts.run_smoke_game import _frame_summary, _resolve_config, _wait_for_execution


def test_resolve_config_overrides_only_timing_fields() -> None:
    config = _resolve_config(max_negotiation_rounds=1, max_messages_per_round=2, max_game_turns=3)

    assert config["timing"]["maxNegotiationRounds"] == 1
    assert config["timing"]["maxMessagesPerAgentPerRound"] == 2
    assert config["timing"]["maxGameTurns"] == 3
    assert config["timing"]["orderRetryLimit"] == 2
    assert config["map"] == "standard"


def test_wait_for_execution_polls_until_terminal_status(monkeypatch: pytest.MonkeyPatch) -> None:
    client = Mock()
    client.describe_execution.side_effect = [
        {"status": "RUNNING"},
        {"status": "RUNNING"},
        {"status": "SUCCEEDED"},
    ]
    sleeps: list[int] = []
    monkeypatch.setattr("scripts.run_smoke_game.time.sleep", sleeps.append)

    result = _wait_for_execution(client, "arn:execution", poll_interval=1, timeout=60)

    assert result["status"] == "SUCCEEDED"
    assert client.describe_execution.call_count == 3
    assert sleeps == [1, 1]


def test_frame_summary_counts_types_and_collects_degraded_events(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = Mock()
    table.query.return_value = {
        "Items": [
            {"type": "BOARD_STATE", "payload": {}},
            {"type": "DEGRADED_EVENT", "payload": {"power": "FRANCE", "reason": "TIMEOUT"}},
            {"type": "DEGRADED_EVENT", "payload": {"power": "ITALY", "reason": "ILLEGAL_ORDER"}},
        ]
    }
    resource = Mock()
    resource.Table.return_value = table
    monkeypatch.setattr("scripts.run_smoke_game.boto3.resource", Mock(return_value=resource))

    summary = _frame_summary("FramesTableName", "game-123")

    assert summary["totalFrames"] == 3
    assert summary["countsByType"] == {"BOARD_STATE": 1, "DEGRADED_EVENT": 2}
    assert summary["degradedEvents"] == [
        {"power": "FRANCE", "reason": "TIMEOUT"},
        {"power": "ITALY", "reason": "ILLEGAL_ORDER"},
    ]
