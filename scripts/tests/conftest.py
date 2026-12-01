from collections.abc import Callable, Iterator
from typing import Any

import boto3
import pytest
from moto import mock_aws

REGION = "eu-central-1"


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


@pytest.fixture
def data_tables(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Any, Any]]:
    """Moto-backed games and frames tables standing in for a deployed Data stack."""
    monkeypatch.setenv("AWS_DEFAULT_REGION", REGION)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    with mock_aws():
        dynamodb = boto3.resource("dynamodb", region_name=REGION)
        yield _create_table(dynamodb, "games"), _create_table(dynamodb, "frames")


@pytest.fixture
def stack_lookup(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """Make each named script module's stack lookup return the ``games``/``frames`` tables."""

    def resolve(stack_name: str, logical_id_prefix: str, resource_type: str, region: str) -> str:
        assert stack_name.startswith("AiDiplomacy-Data-")
        assert resource_type == "AWS::DynamoDB::Table"
        return {"Games": "games", "Frames": "frames"}[logical_id_prefix]

    def patch(*modules: str) -> None:
        for module in modules:
            monkeypatch.setattr(f"{module}._physical_resource_id", resolve)

    return patch
