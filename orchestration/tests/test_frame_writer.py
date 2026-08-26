from typing import Any

import boto3
from moto import mock_aws

from orchestration.frame_writer import lambda_handler


@mock_aws
def test_frame_writer_persists_structured_board_state(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    table = dynamodb.create_table(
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
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")

    lambda_handler(
        {
            "gameId": "game-123",
            "frame": {
                "sk": "FRAME#00001",
                "type": "BOARD_STATE",
                "phase": "1901-SPRING-MOVEMENT",
                "timestamp": "2026-08-26T00:00:00Z",
                "payload": {"units": [{"power": "FRANCE", "location": "Paris"}]},
            },
        },
        None,
    )

    item = table.get_item(Key={"PK": "GAME#game-123", "SK": "FRAME#00001"})["Item"]
    assert item["type"] == "BOARD_STATE"
    assert item["payload"]["units"][0]["power"] == "FRANCE"
