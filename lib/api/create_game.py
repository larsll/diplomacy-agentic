"""Create a game from one resolved configuration and start its execution."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

import boto3

from api.authz import CREATOR, require_role
from api.cors import cors_headers
from config.game_config import InvalidGameConfigError, merge_game_config

_CONFIG_DIR = Path(__file__).parent.parent / "config"
_MOVEMENT_PHASES_ESTIMATE = 10
_ADJUSTMENT_PHASES_ESTIMATE = 5


def lambda_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """Persist a validated game and start the orchestration execution."""
    if (denied := require_role(event, {CREATOR})) is not None:
        return denied
    try:
        body = json.loads(event.get("body") or "{}")
        resolved_config = merge_game_config(body, defaults=_load_default_config())
    except (InvalidGameConfigError, json.JSONDecodeError) as error:
        return _response(event, 400, {"message": str(error)})

    cost_estimate = _estimate_cost(resolved_config)
    game_id = str(uuid4())
    now = datetime.now(UTC).isoformat()
    created_by = event["requestContext"]["authorizer"]["claims"]["sub"]
    games_table = boto3.resource("dynamodb").Table(os.environ["GAMES_TABLE_NAME"])
    games_table.put_item(
        Item={
            "PK": f"GAME#{game_id}",
            "SK": "META",
            "recordType": "GAME",
            "resolvedConfig": _to_dynamodb_value(resolved_config),
            "status": "RUNNING",
            "createdAt": now,
            "createdBy": created_by,
            "totalSpendUsd": 0,
        },
        ConditionExpression="attribute_not_exists(PK)",
    )
    boto3.client("stepfunctions").start_execution(
        stateMachineArn=os.environ["STATE_MACHINE_ARN"],
        name=game_id,
        input=json.dumps({"gameId": game_id, "config": resolved_config}),
    )
    response_body: dict[str, Any] = {
        "gameId": game_id,
        "status": "RUNNING",
        "costEstimateUsd": cost_estimate,
    }
    warning = _budget_warning(resolved_config["budget"]["maxSpendUsd"], cost_estimate)
    if warning:
        response_body["warning"] = warning
    return _response(event, 201, response_body)


def _response(event: dict[str, Any], status_code: int, body: dict[str, Any]) -> dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": cors_headers(event),
        "body": json.dumps(body),
    }


def _load_default_config() -> Mapping[str, Any]:
    parameter = boto3.client("ssm").get_parameter(
        Name=os.environ["DEFAULT_GAME_CONFIG_PARAMETER_NAME"]
    )
    return cast(Mapping[str, Any], json.loads(parameter["Parameter"]["Value"]))


def _to_dynamodb_value(value: Any) -> Any:
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, Mapping):
        return {key: _to_dynamodb_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_to_dynamodb_value(item) for item in value]
    return value


def _estimate_cost(config: Mapping[str, Any]) -> dict[str, float]:
    with (_CONFIG_DIR / "model-catalog.json").open(encoding="utf-8") as catalog_file:
        catalog = json.load(catalog_file)
    pricing = {
        (entry["provider"], entry["modelId"]): (
            entry["inputPricePer1k"],
            entry["outputPricePer1k"],
        )
        for entry in catalog
    }
    negotiation_calls_per_power = (
        config["timing"]["maxNegotiationRounds"]
        * config["timing"]["maxMessagesPerAgentPerRound"]
        * _MOVEMENT_PHASES_ESTIMATE
    )
    estimated_cost = 0.0
    for selection in config["powers"].values():
        input_price, output_price = pricing[(selection["provider"], selection["modelId"])]
        negotiation_cost = negotiation_calls_per_power * (input_price * 0.5 + output_price * 0.25)
        order_cost = _MOVEMENT_PHASES_ESTIMATE * (input_price + output_price * 0.25)
        adjustment_cost = _ADJUSTMENT_PHASES_ESTIMATE * (input_price + output_price * 0.25)
        estimated_cost += negotiation_cost + order_cost + adjustment_cost
    return {"minimum": round(estimated_cost * 0.75, 2), "maximum": round(estimated_cost * 1.25, 2)}


def _budget_warning(budget: float, estimate: Mapping[str, float]) -> str | None:
    if budget < estimate["minimum"]:
        return "The configured budget is below the estimated game cost."
    if budget > estimate["maximum"] * 5:
        return "The configured budget is much higher than the estimated game cost."
    return None
