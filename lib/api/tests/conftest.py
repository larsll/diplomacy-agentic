from collections.abc import Iterator
from typing import Any

import boto3
import pytest
from moto import mock_aws

_STATE_MACHINE_ARN = "arn:aws:states:eu-central-1:111111111111:stateMachine:x"


def _create_table(dynamodb: Any, name: str, *, games: bool) -> Any:
    attributes = [
        {"AttributeName": "PK", "AttributeType": "S"},
        {"AttributeName": "SK", "AttributeType": "S"},
    ]
    extra: dict[str, Any] = {}
    if games:
        attributes += [
            {"AttributeName": "recordType", "AttributeType": "S"},
            {"AttributeName": "createdAt", "AttributeType": "S"},
        ]
        extra["GlobalSecondaryIndexes"] = [
            {
                "IndexName": "ByCreatedAt",
                "KeySchema": [
                    {"AttributeName": "recordType", "KeyType": "HASH"},
                    {"AttributeName": "createdAt", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            }
        ]
    return dynamodb.create_table(
        TableName=name,
        KeySchema=[
            {"AttributeName": "PK", "KeyType": "HASH"},
            {"AttributeName": "SK", "KeyType": "RANGE"},
        ],
        AttributeDefinitions=attributes,
        BillingMode="PAY_PER_REQUEST",
        **extra,
    )


@pytest.fixture
def deployed_tables(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Any, Any]]:
    """Moto-backed games and frames tables with the handler environment variables set."""
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    monkeypatch.setenv("STATE_MACHINE_ARN", _STATE_MACHINE_ARN)
    monkeypatch.setenv("HUNG_AFTER_SECONDS", "3600")
    with mock_aws():
        dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
        yield (
            _create_table(dynamodb, "games", games=True),
            _create_table(dynamodb, "frames", games=False),
        )
