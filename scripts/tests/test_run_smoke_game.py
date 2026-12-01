from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest

from scripts.run_smoke_game import (
    _frame_summary,
    _physical_resource_id,
    _resolve_config,
    _wait_for_execution,
)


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


@pytest.mark.parametrize("terminal", ["SUCCEEDED", "FAILED", "TIMED_OUT", "ABORTED"])
def test_wait_for_execution_returns_the_description_for_every_terminal_status(
    monkeypatch: pytest.MonkeyPatch, terminal: str
) -> None:
    client = Mock()
    client.describe_execution.return_value = {"status": terminal, "executionArn": "arn:execution"}
    monkeypatch.setattr("scripts.run_smoke_game.time.sleep", Mock(side_effect=AssertionError))

    result = _wait_for_execution(client, "arn:execution", poll_interval=1, timeout=60)

    assert result == {"status": terminal, "executionArn": "arn:execution"}
    client.describe_execution.assert_called_once_with(executionArn="arn:execution")


def test_wait_for_execution_times_out_with_the_last_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [0.0]

    def sleep(seconds: float) -> None:
        now[0] += seconds
        assert now[0] < 100, "the wait never timed out"

    monkeypatch.setattr(
        "scripts.run_smoke_game.time", SimpleNamespace(monotonic=lambda: now[0], sleep=sleep)
    )
    client = Mock()
    client.describe_execution.return_value = {"status": "RUNNING"}

    with pytest.raises(TimeoutError, match=r"within 25s \(last status: RUNNING\)"):
        _wait_for_execution(client, "arn:execution", poll_interval=10, timeout=25)

    # Polled at t=0, 10, 20 and 30; the poll after the deadline is the last one.
    assert client.describe_execution.call_count == 4


def _stack_pages(*pages: list[dict[str, str]]) -> Mock:
    paginator = Mock()
    paginator.paginate.return_value = [{"StackResourceSummaries": page} for page in pages]
    client = Mock()
    client.get_paginator.return_value = paginator
    return client


def _resource(logical_id: str, resource_type: str, physical_id: str) -> dict[str, str]:
    return {
        "LogicalResourceId": logical_id,
        "ResourceType": resource_type,
        "PhysicalResourceId": physical_id,
    }


def test_physical_resource_id_matches_type_and_logical_id_prefix_across_pages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _stack_pages(
        [
            _resource("GamesAudit1A2B", "AWS::Logs::LogGroup", "audit-log-group"),
            _resource("FramesTable9F", "AWS::DynamoDB::Table", "frames-table"),
        ],
        [_resource("GamesTableAB12", "AWS::DynamoDB::Table", "games-table")],
    )
    monkeypatch.setattr("scripts.run_smoke_game.boto3.client", Mock(return_value=client))

    resolved = _physical_resource_id("Stack", "Games", "AWS::DynamoDB::Table", "eu-central-1")

    assert resolved == "games-table"
    client.get_paginator.return_value.paginate.assert_called_once_with(StackName="Stack")


@pytest.mark.parametrize("matches", [0, 2])
def test_physical_resource_id_requires_exactly_one_match(
    monkeypatch: pytest.MonkeyPatch, matches: int
) -> None:
    client = _stack_pages(
        [_resource(f"GamesTable{n}", "AWS::DynamoDB::Table", f"table-{n}") for n in range(matches)]
        + [_resource("GamesTopic", "AWS::SNS::Topic", "topic")]
    )
    monkeypatch.setattr("scripts.run_smoke_game.boto3.client", Mock(return_value=client))

    with pytest.raises(LookupError, match=rf"found {matches}$"):
        _physical_resource_id("Stack", "Games", "AWS::DynamoDB::Table", "eu-central-1")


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


def test_frame_summary_combines_every_page_of_frames(monkeypatch: pytest.MonkeyPatch) -> None:
    table = Mock()
    table.query.side_effect = [
        {
            "Items": [{"type": "BOARD_STATE"}, {"type": "MESSAGE"}],
            "LastEvaluatedKey": {"SK": "FRAME#00002"},
        },
        {
            "Items": [
                {"type": "MESSAGE"},
                {"type": "DEGRADED_EVENT", "payload": {"power": "FRANCE", "reason": "TIMEOUT"}},
            ]
        },
    ]
    resource = Mock()
    resource.Table.return_value = table
    monkeypatch.setattr("scripts.run_smoke_game.boto3.resource", Mock(return_value=resource))

    summary = _frame_summary("FramesTableName", "game-123")

    assert summary["totalFrames"] == 4
    assert summary["countsByType"] == {"BOARD_STATE": 1, "MESSAGE": 2, "DEGRADED_EVENT": 1}
    assert summary["degradedEvents"] == [{"power": "FRANCE", "reason": "TIMEOUT"}]
    second_query = table.query.call_args_list[1].kwargs
    assert second_query["ExclusiveStartKey"] == {"SK": "FRAME#00002"}
