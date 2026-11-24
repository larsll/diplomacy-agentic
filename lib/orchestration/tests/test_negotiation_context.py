from typing import Any

import boto3
import pytest
from moto import mock_aws

from orchestration.negotiation_context import (
    diary_recorded,
    lambda_handler,
    load_messages_for_round,
)


def _create_frames_table(dynamodb: Any) -> Any:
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


@mock_aws
def test_context_returns_only_private_inbox_and_public_press(monkeypatch: Any) -> None:
    table = _create_frames_table(boto3.resource("dynamodb", region_name="eu-central-1"))
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    for sequence, sender, recipient, body in [
        (1, "ENGLAND", "FRANCE", "Private for France."),
        (2, "GERMANY", "PUBLIC", "Public announcement."),
        (3, "ITALY", "AUSTRIA", "Private for Austria."),
    ]:
        table.put_item(
            Item={
                "PK": "GAME#game-123",
                "SK": f"FRAME#{sequence:05d}",
                "type": "MESSAGE",
                "phase": "1901-SPRING-MOVEMENT",
                "payload": {"from": sender, "to": recipient, "body": body, "round": 1},
            }
        )

    result = lambda_handler(
        {"gameId": "game-123", "power": "FRANCE", "phase": "1901-SPRING-MOVEMENT", "round": 2},
        None,
    )

    assert result == {
        "messages": [
            {"from": "ENGLAND", "to": "FRANCE", "body": "Private for France."},
            {"from": "GERMANY", "to": "PUBLIC", "body": "Public announcement."},
        ]
    }


@mock_aws
def test_context_excludes_messages_from_other_phases(monkeypatch: Any) -> None:
    table = _create_frames_table(boto3.resource("dynamodb", region_name="eu-central-1"))
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    table.put_item(
        Item={
            "PK": "GAME#game-123",
            "SK": "FRAME#00001",
            "type": "MESSAGE",
            "phase": "1901-SPRING-MOVEMENT",
            "payload": {
                "from": "ENGLAND",
                "to": "FRANCE",
                "body": "Old turn's message.",
                "round": 1,
            },
        }
    )

    result = lambda_handler(
        {"gameId": "game-123", "power": "FRANCE", "phase": "1901-FALL-MOVEMENT", "round": 2},
        None,
    )

    assert result == {"messages": []}


@mock_aws
def test_context_excludes_messages_from_earlier_rounds(monkeypatch: Any) -> None:
    table = _create_frames_table(boto3.resource("dynamodb", region_name="eu-central-1"))
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    table.put_item(
        Item={
            "PK": "GAME#game-123",
            "SK": "FRAME#00001",
            "type": "MESSAGE",
            "phase": "1901-SPRING-MOVEMENT",
            "payload": {"from": "ENGLAND", "to": "FRANCE", "body": "Round 1 message.", "round": 1},
        }
    )

    # Round 3's inbox is round 2's messages only - round 1's message was already shown to
    # FRANCE as part of round 2's inbox and must not resurface as "new" again.
    result = lambda_handler(
        {"gameId": "game-123", "power": "FRANCE", "phase": "1901-SPRING-MOVEMENT", "round": 3},
        None,
    )

    assert result == {"messages": []}


def test_context_round_one_returns_no_messages() -> None:
    result = lambda_handler(
        {"gameId": "game-123", "power": "FRANCE", "phase": "1901-SPRING-MOVEMENT", "round": 1},
        None,
    )

    assert result == {"messages": []}


@mock_aws
def test_load_messages_for_round_returns_only_visible_messages_from_that_round(
    monkeypatch: Any,
) -> None:
    table = _create_frames_table(boto3.resource("dynamodb", region_name="eu-central-1"))
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    for sequence, phase, round_number, sender, recipient, body in [
        (1, "1901-SPRING-MOVEMENT", 2, "ENGLAND", "FRANCE", "Earlier round."),
        (2, "1901-SPRING-MOVEMENT", 3, "ENGLAND", "FRANCE", "Final private message."),
        (3, "1901-SPRING-MOVEMENT", 3, "GERMANY", "PUBLIC", "Final public message."),
        (4, "1901-SPRING-MOVEMENT", 3, "ITALY", "AUSTRIA", "Not for France."),
        (5, "1901-FALL-MOVEMENT", 3, "RUSSIA", "FRANCE", "Other phase."),
        (6, "1901-SPRING-MOVEMENT", 1, "GERMANY", "FRANCE", "Single-round message."),
    ]:
        table.put_item(
            Item={
                "PK": "GAME#game-123",
                "SK": f"FRAME#{sequence:05d}",
                "type": "MESSAGE",
                "phase": phase,
                "payload": {
                    "from": sender,
                    "to": recipient,
                    "body": body,
                    "round": round_number,
                },
            }
        )

    assert load_messages_for_round("game-123", "FRANCE", "1901-SPRING-MOVEMENT", 3) == [
        {"from": "ENGLAND", "to": "FRANCE", "body": "Final private message."},
        {"from": "GERMANY", "to": "PUBLIC", "body": "Final public message."},
    ]
    assert load_messages_for_round("game-123", "FRANCE", "1901-SPRING-MOVEMENT", 1) == [
        {"from": "GERMANY", "to": "FRANCE", "body": "Single-round message."}
    ]


def test_context_rejects_unknown_power() -> None:
    with pytest.raises(ValueError, match="Unknown receiving power"):
        lambda_handler(
            {"gameId": "game-123", "power": "SPAIN", "phase": "1901-SPRING-MOVEMENT", "round": 2},
            None,
        )


@mock_aws
def test_diary_recorded_matches_only_the_power_and_phase(monkeypatch: Any) -> None:
    table = _create_frames_table(boto3.resource("dynamodb", region_name="eu-central-1"))
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    for sequence, frame_type, phase, power in [
        (1, "DIARY_ENTRY", "1901-FALL-MOVEMENT", "FRANCE"),
        (2, "DIARY_ENTRY", "1901-SPRING-MOVEMENT", "ENGLAND"),
        (3, "DEGRADED_EVENT", "1902-SPRING-MOVEMENT", "FRANCE"),
    ]:
        table.put_item(
            Item={
                "PK": "GAME#game-123",
                "SK": f"FRAME#{sequence:05d}",
                "type": frame_type,
                "phase": phase,
                "payload": {"power": power},
            }
        )

    assert diary_recorded("game-123", "FRANCE", "1901-FALL-MOVEMENT")
    assert not diary_recorded("game-123", "FRANCE", "1901-SPRING-MOVEMENT")
    assert not diary_recorded("game-123", "FRANCE", "1902-SPRING-MOVEMENT")
