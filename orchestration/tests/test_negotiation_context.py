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
                "payload": {"from": sender, "to": recipient, "body": body},
            }
        )

    result = lambda_handler({"gameId": "game-123", "power": "FRANCE"}, None)

    assert result == {
        "messages": [
            {"from": "ENGLAND", "to": "FRANCE", "body": "Private for France."},
            {"from": "GERMANY", "to": "PUBLIC", "body": "Public announcement."},
        ]
    }


def test_context_rejects_unknown_power() -> None:
    with pytest.raises(ValueError, match="Unknown receiving power"):
        lambda_handler({"gameId": "game-123", "power": "SPAIN"}, None)
