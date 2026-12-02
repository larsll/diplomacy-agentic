"""Create a game from one resolved configuration and start its execution."""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, cast
from uuid import uuid4

import boto3
from botocore.exceptions import ClientError

from api.authz import CREATOR, require_role
from api.cors import cors_headers
from config.catalog import (
    enabled_external_providers,
    find_entry,
    is_subscription_billed,
    load_catalog,
)
from config.game_config import InvalidGameConfigError, merge_game_config

logger = logging.getLogger(__name__)

# A game turn is one game year: a spring and a fall movement phase, plus one adjustment phase.
_MOVEMENT_PHASES_PER_TURN = 2
_ADJUSTMENT_PHASES_PER_TURN = 1
# Share of order calls expected to need each allowed correction retry.
_RETRY_SHARE_PER_ALLOWED_RETRY = 0.25


def lambda_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """Persist a validated game and start the orchestration execution."""
    if (denied := require_role(event, {CREATOR})) is not None:
        return denied
    try:
        body = json.loads(event.get("body") or "{}")
        if not isinstance(body, dict):
            raise InvalidGameConfigError("Game configuration must be a JSON object")
        resolved_config = merge_game_config(
            body, defaults=_load_default_config(), enabled_providers=enabled_external_providers()
        )
    except (InvalidGameConfigError, json.JSONDecodeError) as error:
        return _response(event, 400, {"message": str(error)})

    catalog = load_catalog()
    cost_estimate = _estimate_cost(resolved_config, catalog)
    unmetered_powers = _unmetered_powers(resolved_config, catalog)
    game_id = str(uuid4())
    created_by = event["requestContext"]["authorizer"]["claims"]["sub"]
    try:
        start_game(
            games_table=boto3.resource("dynamodb").Table(os.environ["GAMES_TABLE_NAME"]),
            stepfunctions=boto3.client("stepfunctions"),
            state_machine_arn=os.environ["STATE_MACHINE_ARN"],
            game_id=game_id,
            resolved_config=resolved_config,
            created_by=created_by,
        )
    except GameStartError:
        return _response(
            event, 503, {"message": "The game could not be started. Please try again."}
        )
    response_body: dict[str, Any] = {
        "gameId": game_id,
        "status": "RUNNING",
        "costEstimateUsd": cost_estimate,
    }
    warnings = [
        warning
        for warning in (
            _budget_warning(resolved_config["budget"]["maxSpendUsd"], cost_estimate),
            _unmetered_warning(unmetered_powers),
        )
        if warning
    ]
    if warnings:
        response_body["warning"] = " ".join(warnings)
    if unmetered_powers:
        response_body["unmeteredPowers"] = unmetered_powers
    return _response(event, 201, response_body)


class GameStartError(RuntimeError):
    """Raised when a game's execution could not be started; its META item has been removed."""


def start_game(
    *,
    games_table: Any,
    stepfunctions: Any,
    state_machine_arn: str,
    game_id: str,
    resolved_config: Mapping[str, Any],
    created_by: str,
) -> None:
    """Write the game's META item, then start its execution.

    Every start path must go through here: the budget gate reads ``resolvedConfig`` from META
    after each season, so an execution without it cannot finish.
    """
    games_table.put_item(
        Item={
            "PK": f"GAME#{game_id}",
            "SK": "META",
            "recordType": "GAME",
            "resolvedConfig": _to_dynamodb_value(resolved_config),
            "status": "RUNNING",
            "createdAt": datetime.now(UTC).isoformat(),
            "createdBy": created_by,
            "totalSpendUsd": 0,
        },
        ConditionExpression="attribute_not_exists(PK)",
    )
    try:
        stepfunctions.start_execution(
            stateMachineArn=state_machine_arn,
            name=game_id,
            input=json.dumps({"gameId": game_id, "config": resolved_config}),
        )
    except ClientError as error:
        # No execution means the stored game could never finish; do not leave it RUNNING.
        logger.exception("Could not start the execution for game %s", game_id)
        games_table.delete_item(Key={"PK": f"GAME#{game_id}", "SK": "META"})
        raise GameStartError(game_id) from error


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


def _estimate_cost(config: Mapping[str, Any], catalog: list[dict[str, Any]]) -> dict[str, float]:
    timing = config["timing"]
    movement_phases = timing["maxGameTurns"] * _MOVEMENT_PHASES_PER_TURN
    adjustment_phases = timing["maxGameTurns"] * _ADJUSTMENT_PHASES_PER_TURN
    order_attempts = 1 + timing["orderRetryLimit"] * _RETRY_SHARE_PER_ALLOWED_RETRY
    negotiation_calls_per_power = (
        timing["maxNegotiationRounds"] * timing["maxMessagesPerAgentPerRound"] * movement_phases
    )
    estimated_cost = 0.0
    for selection in config["powers"].values():
        entry = find_entry(catalog, selection["provider"], selection["modelId"])
        if is_subscription_billed(entry):
            continue
        input_price, output_price = entry["inputPricePer1k"], entry["outputPricePer1k"]
        negotiation_cost = negotiation_calls_per_power * (input_price * 0.5 + output_price * 0.25)
        call_cost = (input_price + output_price * 0.25) * order_attempts
        order_cost = movement_phases * call_cost
        adjustment_cost = adjustment_phases * call_cost
        estimated_cost += negotiation_cost + order_cost + adjustment_cost
    return {"minimum": round(estimated_cost * 0.75, 2), "maximum": round(estimated_cost * 1.25, 2)}


def _unmetered_powers(config: Mapping[str, Any], catalog: list[dict[str, Any]]) -> list[str]:
    return sorted(
        power
        for power, selection in config["powers"].items()
        if is_subscription_billed(find_entry(catalog, selection["provider"], selection["modelId"]))
    )


def _unmetered_warning(powers: list[str]) -> str | None:
    if not powers:
        return None
    return (
        f"{', '.join(powers)} use subscription billing: their usage is not included in the USD "
        "estimate and is not limited by the USD budget."
    )


def _budget_warning(budget: float, estimate: Mapping[str, float]) -> str | None:
    if budget < estimate["minimum"]:
        return "The configured budget is below the estimated game cost."
    if budget > estimate["maximum"] * 5:
        return "The configured budget is much higher than the estimated game cost."
    return None
