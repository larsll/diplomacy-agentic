from typing import Any

import boto3
import pytest
from moto import mock_aws

from orchestration.negotiation_writer import (
    build_pass_frame,
    evaluate_negotiation_turn,
    lambda_handler,
)


def _create_table(dynamodb: Any, name: str) -> Any:
    return dynamodb.create_table(
        TableName=name,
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


@mock_aws
def test_negotiation_writer_persists_ordered_message_frames(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    frames_table = _create_table(dynamodb, "frames")
    _create_table(dynamodb, "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")

    result = lambda_handler(
        {
            "gameId": "game-123",
            "power": "FRANCE",
            "phase": "1901-SPRING-NEGOTIATION-R1",
            "timestamp": "2026-08-27T00:00:00Z",
            "maxMessages": 3,
            "toolCalls": [
                {
                    "id": "tool-1",
                    "name": "send_messages",
                    "input": {
                        "messages": [
                            {"to": "ENGLAND", "body": "Let us cooperate."},
                            {"to": "PUBLIC", "body": "France seeks peace."},
                        ]
                    },
                },
                {"id": "tool-2", "name": "submit_orders", "input": {"orders": ["A PAR - BUR"]}},
            ],
        },
        None,
    )

    items = frames_table.query(
        KeyConditionExpression=boto3.dynamodb.conditions.Key("PK").eq("GAME#game-123")
    )["Items"]
    assert result == {"written": 2, "ready": True}
    assert [item["SK"] for item in items] == ["FRAME#00001", "FRAME#00002", "FRAME#00003"]
    assert items[0]["payload"] == {
        "from": "FRANCE",
        "to": "ENGLAND",
        "body": "Let us cooperate.",
        "round": 1,
    }
    assert items[2]["type"] == "NEGOTIATION_READY"
    assert items[2]["payload"] == {"power": "FRANCE", "via": "submit_orders", "round": 1}


@mock_aws
def test_negotiation_writer_normalizes_all_recipient_to_public(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    frames_table = _create_table(dynamodb, "frames")
    _create_table(dynamodb, "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")

    result = lambda_handler(
        {
            "gameId": "game-123",
            "power": "FRANCE",
            "phase": "1901-SPRING-NEGOTIATION-R1",
            "timestamp": "2026-08-27T00:00:00Z",
            "maxMessages": 3,
            "toolCalls": [
                {
                    "id": "tool-1",
                    "name": "send_messages",
                    "input": {"messages": [{"to": "ALL", "body": "Peace for all."}]},
                },
            ],
        },
        None,
    )

    items = frames_table.query(
        KeyConditionExpression=boto3.dynamodb.conditions.Key("PK").eq("GAME#game-123")
    )["Items"]
    assert result == {"written": 1, "ready": False}
    assert items[0]["payload"] == {
        "from": "FRANCE",
        "to": "PUBLIC",
        "body": "Peace for all.",
        "round": 1,
    }


@mock_aws
def test_negotiation_writer_treats_orders_only_as_readiness(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    frames_table = _create_table(dynamodb, "frames")
    _create_table(dynamodb, "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")

    result = lambda_handler(
        {
            "gameId": "game-123",
            "power": "FRANCE",
            "phase": "1901-SPRING-NEGOTIATION-R1",
            "timestamp": "2026-08-27T00:00:00Z",
            "maxMessages": 8,
            "toolCalls": [
                {"id": "tool-1", "name": "submit_orders", "input": {"orders": ["A PAR - BUR"]}}
            ],
        },
        None,
    )

    assert result == {"written": 0, "ready": True}
    items = frames_table.scan()["Items"]
    assert len(items) == 1
    assert items[0]["type"] == "NEGOTIATION_READY"
    assert items[0]["payload"] == {"power": "FRANCE", "via": "submit_orders", "round": 1}


@mock_aws
def test_negotiation_writer_treats_end_negotiation_as_readiness(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    frames_table = _create_table(dynamodb, "frames")
    _create_table(dynamodb, "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")

    result = lambda_handler(
        {
            "gameId": "game-123",
            "power": "FRANCE",
            "phase": "1901-SPRING-NEGOTIATION-R1",
            "timestamp": "2026-08-27T00:00:00Z",
            "maxMessages": 8,
            "toolCalls": [{"id": "tool-1", "name": "end_negotiation", "input": {}}],
        },
        None,
    )

    assert result == {"written": 0, "ready": True}
    items = frames_table.scan()["Items"]
    assert len(items) == 1
    assert items[0]["type"] == "NEGOTIATION_READY"
    assert items[0]["payload"] == {"power": "FRANCE", "via": "end_negotiation", "round": 1}


def test_empty_send_messages_input_error_points_to_end_negotiation() -> None:
    # Game bb70db6d: qwen3-32b sent send_messages with input {} on every retry.
    result = evaluate_negotiation_turn(
        "RUSSIA",
        "1902-FALL-MOVEMENT",
        2,
        "2026-10-19T13:48:25Z",
        [{"id": "tool-1", "name": "send_messages", "input": {}}],
        8,
    )

    assert not result.all_valid
    [tool_result] = result.tool_results
    assert tool_result.status == "error"
    assert '{"messages": [{"to":' in tool_result.text
    assert "call end_negotiation instead" in tool_result.text


def _send_messages_call(call_id: str, count: int) -> dict[str, Any]:
    return {
        "id": call_id,
        "name": "send_messages",
        "input": {"messages": [{"to": "ENGLAND", "body": f"note {i}"} for i in range(count)]},
    }


@pytest.mark.parametrize("sent", [2, 3])
def test_message_cap_allows_up_to_and_including_the_limit(sent: int) -> None:
    result = evaluate_negotiation_turn(
        "FRANCE", "1901-SPRING-MOVEMENT", 1, "t", [_send_messages_call("t1", sent)], 3
    )

    assert result.all_valid
    assert [frame["type"] for frame in result.frames] == ["MESSAGE"] * sent


def test_message_cap_rejects_the_whole_call_above_the_limit() -> None:
    result = evaluate_negotiation_turn(
        "FRANCE", "1901-SPRING-MOVEMENT", 1, "t", [_send_messages_call("t1", 4)], 3
    )

    assert not result.all_valid
    assert result.frames == []
    [tool_result] = result.tool_results
    assert tool_result.status == "error"
    assert "sent 4 message(s) but only 3 remain" in tool_result.text


def test_message_cap_is_shared_across_send_messages_calls_in_one_turn() -> None:
    result = evaluate_negotiation_turn(
        "FRANCE",
        "1901-SPRING-MOVEMENT",
        1,
        "t",
        [_send_messages_call("t1", 2), _send_messages_call("t2", 2)],
        3,
    )

    assert not result.all_valid
    first, second = result.tool_results
    assert first.status == "success"
    assert second.status == "error"
    assert "only 1 remain" in second.text


def test_empty_placeholder_message_entries_are_dropped() -> None:
    # Game 040994d5: England's model prefixed real messages with {"to": "", "body": ""}.
    result = evaluate_negotiation_turn(
        "ENGLAND",
        "1903-FALL-MOVEMENT",
        1,
        "2026-11-25T07:38:21Z",
        [
            {
                "id": "tool-1",
                "name": "send_messages",
                "input": {
                    "messages": [
                        {"to": "", "body": ""},
                        {"to": ":", "body": ""},
                        {"to": "FRANCE", "body": "Still interested?"},
                    ]
                },
            }
        ],
        8,
    )

    assert result.all_valid
    assert [frame["payload"]["to"] for frame in result.frames] == ["FRANCE"]


def test_placeholder_only_or_bodied_blank_recipient_is_still_rejected() -> None:
    only_placeholder = evaluate_negotiation_turn(
        "ENGLAND",
        "1903-FALL-MOVEMENT",
        1,
        "2026-11-25T07:38:21Z",
        [{"id": "t", "name": "send_messages", "input": {"messages": [{"to": "", "body": ""}]}}],
        8,
    )
    with_body = evaluate_negotiation_turn(
        "ENGLAND",
        "1903-FALL-MOVEMENT",
        1,
        "2026-11-25T07:38:21Z",
        [{"id": "t", "name": "send_messages", "input": {"messages": [{"to": "", "body": "Hi"}]}}],
        8,
    )

    assert not only_placeholder.all_valid
    assert not with_body.all_valid
    assert "invalid recipient" in with_body.tool_results[0].text


def test_build_pass_frame_records_the_ignored_tools() -> None:
    frame = build_pass_frame(
        "FRANCE",
        "1901-SPRING-MOVEMENT",
        2,
        "2026-08-27T00:00:00Z",
        [{"id": "tool-1", "name": "diary_entry", "input": {}}],
    )

    assert frame == {
        "type": "NEGOTIATION_PASS",
        "phase": "1901-SPRING-MOVEMENT",
        "timestamp": "2026-08-27T00:00:00Z",
        "payload": {"power": "FRANCE", "round": 2, "tools": ["diary_entry"]},
    }


@mock_aws
def test_negotiation_writer_ignores_diary_entry_calls(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    frames_table = _create_table(dynamodb, "frames")
    _create_table(dynamodb, "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")

    result = lambda_handler(
        {
            "gameId": "game-123",
            "power": "FRANCE",
            "phase": "1901-SPRING-NEGOTIATION-R1",
            "timestamp": "2026-08-27T00:00:00Z",
            "maxMessages": 8,
            "toolCalls": [
                {"id": "tool-1", "name": "diary_entry", "input": {"summary": "s", "plan": "p"}},
                {"id": "tool-2", "name": "submit_orders", "input": {"orders": []}},
            ],
        },
        None,
    )

    assert result == {"written": 0, "ready": True}
    items = frames_table.scan()["Items"]
    assert len(items) == 1
    assert items[0]["type"] == "NEGOTIATION_READY"


@mock_aws
def test_negotiation_writer_rejects_invalid_recipient(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    frames_table = _create_table(dynamodb, "frames")
    _create_table(dynamodb, "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")

    with pytest.raises(
        ValueError, match=r"invalid recipient.*Valid recipients|invalid recipient.*one of: .*PUBLIC"
    ):
        lambda_handler(
            {
                "gameId": "game-123",
                "power": "FRANCE",
                "phase": "1901-SPRING-NEGOTIATION-R1",
                "timestamp": "2026-08-27T00:00:00Z",
                "maxMessages": 3,
                "toolCalls": [
                    {
                        "id": "tool-1",
                        "name": "send_messages",
                        "input": {
                            "messages": [
                                {"to": "ENGLAND", "body": "Let us cooperate."},
                                {"to": "FRANCE", "body": "Hello"},
                            ]
                        },
                    },
                ],
            },
            None,
        )

    assert frames_table.scan()["Items"] == []


@mock_aws
def test_negotiation_writer_rejects_unknown_tool_call(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    _create_table(dynamodb, "frames")
    _create_table(dynamodb, "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")

    with pytest.raises(ValueError, match="Unknown tool"):
        lambda_handler(
            {
                "gameId": "game-123",
                "power": "FRANCE",
                "phase": "1901-SPRING-NEGOTIATION-R1",
                "timestamp": "2026-08-27T00:00:00Z",
                "maxMessages": 3,
                "toolCalls": [{"id": "tool-1", "name": "file_operations", "input": {}}],
            },
            None,
        )
