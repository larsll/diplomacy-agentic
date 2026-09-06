from typing import Any

import boto3
import pytest
from moto import mock_aws

from orchestration.negotiation_context import lambda_handler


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


def test_context_rejects_unknown_power() -> None:
    with pytest.raises(ValueError, match="Unknown receiving power"):
        lambda_handler(
            {"gameId": "game-123", "power": "SPAIN", "phase": "1901-SPRING-MOVEMENT", "round": 2},
            None,
        )
