import json
from typing import Any
from unittest.mock import Mock, patch

import boto3
import pytest
from moto import mock_aws

from api import create_game, get_config
from api.cost_estimate import estimate_cost
from config import game_config
from config.catalog import load_catalog
from config.game_config import merge_game_config

_OLLAMA = {
    "provider": "ollama-cloud",
    "modelId": "gpt-oss:120b",
    "displayName": "GPT-OSS 120B (Ollama)",
    "apiFormat": "responses",
    "inputPricePer1k": 0.001,
    "outputPricePer1k": 0.002,
}
_SUBSCRIPTION = {
    "provider": "ollama-cloud",
    "modelId": "pro-model",
    "displayName": "Pro model",
    "apiFormat": "responses",
    "billing": "subscription",
}
_EVENT = {
    "body": json.dumps(
        {
            "timing": {"maxNegotiationRounds": 1},
            "powers": {"ENGLAND": {"provider": "ollama-cloud", "modelId": "gpt-oss:120b"}},
        }
    ),
    "requestContext": {
        "authorizer": {"claims": {"sub": "user-123", "cognito:groups": ["GameCreators"]}}
    },
}


@pytest.fixture
def catalog(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    entries = [*load_catalog(), _OLLAMA, _SUBSCRIPTION]
    monkeypatch.setattr(game_config, "load_catalog", lambda: entries)
    monkeypatch.setattr(create_game, "load_catalog", lambda: entries)
    monkeypatch.setattr(get_config, "load_catalog", lambda: entries, raising=False)
    return entries


def test_disabled_provider_is_rejected_before_persistence_or_execution(
    monkeypatch: pytest.MonkeyPatch, catalog: list[dict[str, Any]]
) -> None:
    monkeypatch.delenv("ENABLED_EXTERNAL_PROVIDERS", raising=False)
    boto = Mock()

    with (
        patch("api.create_game._load_default_config", return_value=merge_game_config()),
        patch("api.create_game.boto3", boto),
    ):
        response = create_game.lambda_handler(_EVENT, None)

    assert response["statusCode"] == 400
    assert "not enabled" in json.loads(response["body"])["message"]
    boto.resource.assert_not_called()
    boto.client.assert_not_called()


def test_deprecated_model_is_rejected_before_persistence_or_execution(
    monkeypatch: pytest.MonkeyPatch, catalog: list[dict[str, Any]]
) -> None:
    monkeypatch.setenv("ENABLED_EXTERNAL_PROVIDERS", "ollama-cloud")
    index = next(i for i, entry in enumerate(catalog) if entry["modelId"] == "gpt-oss:120b")
    catalog[index] = {**catalog[index], "deprecated": True}
    boto = Mock()
    with (
        patch("api.create_game._load_default_config", return_value=merge_game_config()),
        patch("api.create_game.boto3", boto),
    ):
        response = create_game.lambda_handler(_EVENT, None)

    assert response["statusCode"] == 400
    assert "Deprecated" in json.loads(response["body"])["message"]
    boto.resource.assert_not_called()
    boto.client.assert_not_called()


@pytest.mark.parametrize(
    "selection",
    [
        {"reasoningLevel": "invented"},
        {
            "provider": "bedrock-runtime",
            "modelId": "eu.amazon.nova-pro-v1:0",
            "reasoningLevel": "off",
        },
    ],
)
def test_invalid_reasoning_is_rejected_before_persistence(
    selection: dict[str, str],
) -> None:
    event = {**_EVENT, "body": json.dumps({"powers": {"AUSTRIA": selection}})}
    boto = Mock()
    with (
        patch("api.create_game._load_default_config", return_value=merge_game_config()),
        patch("api.create_game.boto3", boto),
    ):
        response = create_game.lambda_handler(event, None)
    assert response["statusCode"] == 400
    boto.resource.assert_not_called()
    boto.client.assert_not_called()


def _create(monkeypatch: pytest.MonkeyPatch, event: dict[str, Any]) -> dict[str, Any]:
    monkeypatch.setenv("ENABLED_EXTERNAL_PROVIDERS", "ollama-cloud")
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv(
        "STATE_MACHINE_ARN", "arn:aws:states:eu-central-1:111111111111:stateMachine:x"
    )
    boto3.resource("dynamodb", region_name="eu-central-1").create_table(
        TableName="games",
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
    stepfunctions = Mock()
    real_client = boto3.client

    def client(service: str, *args: Any, **kwargs: Any) -> Any:
        return (
            stepfunctions if service == "stepfunctions" else real_client(service, *args, **kwargs)
        )

    with (
        patch("api.create_game._load_default_config", return_value=merge_game_config()),
        patch("api.create_game.boto3.client", side_effect=client),
    ):
        response = create_game.lambda_handler(event, None)
    stepfunctions.start_execution.assert_called_once()
    started = json.loads(stepfunctions.start_execution.call_args.kwargs["input"])
    assert started["config"]["powers"]["ENGLAND"]["provider"] == "ollama-cloud"
    return response


@mock_aws
def test_enabled_provider_game_is_priced_by_provider_and_model_pair(
    monkeypatch: pytest.MonkeyPatch, catalog: list[dict[str, Any]]
) -> None:
    response = _create(monkeypatch, _EVENT)

    body = json.loads(response["body"])
    assert response["statusCode"] == 201
    assert body["costEstimateUsd"]["minimum"] > 0
    assert "unmeteredPowers" not in body


@mock_aws
def test_subscription_models_are_excluded_from_the_estimate_with_a_warning(
    monkeypatch: pytest.MonkeyPatch, catalog: list[dict[str, Any]]
) -> None:
    only_subscription = {
        "timing": {"maxNegotiationRounds": 1},
        "powers": {
            power: {"provider": "ollama-cloud", "modelId": "pro-model"}
            for power in merge_game_config()["powers"]
        },
    }
    event = {**_EVENT, "body": json.dumps(only_subscription)}
    event_config = merge_game_config(only_subscription)
    response = _create(monkeypatch, event)

    body = json.loads(response["body"])
    # Only the (metered) narrator remains in the estimate.
    assert body["costEstimateUsd"] == estimate_cost({**event_config, "powers": {}})
    assert sorted(body["unmeteredPowers"]) == sorted(merge_game_config()["powers"])
    assert "subscription billing" in body["warning"]


@mock_aws
def test_get_config_reports_provider_status_without_endpoints_or_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    boto3.client("ssm", region_name="eu-central-1").put_parameter(
        Name="/ai-diplomacy/dev/default-game-config",
        Value=json.dumps(merge_game_config()),
        Type="String",
    )
    monkeypatch.setenv(
        "DEFAULT_GAME_CONFIG_PARAMETER_NAME", "/ai-diplomacy/dev/default-game-config"
    )
    monkeypatch.setenv("ENABLED_EXTERNAL_PROVIDERS", "huggingface")
    claims = {"sub": "viewer", "cognito:groups": ["GameViewers"]}

    response = get_config.lambda_handler(
        {"requestContext": {"authorizer": {"claims": claims}}}, None
    )

    body = json.loads(response["body"])
    statuses = {status["provider"]: status for status in body["providers"]}
    assert statuses["huggingface"]["enabled"] is True
    assert statuses["ollama-cloud"]["enabled"] is False
    assert statuses["bedrock-runtime"]["enabled"] is True
    assert "https://" not in json.dumps(body["providers"])
