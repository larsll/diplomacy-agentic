"""Scripted stand-in for ``agents.harness_bridge``, deployed in place of the agent turn Lambdas.

AWS Emulator does not implement ``bedrock-agentcore:InvokeAgentRuntime``, so the six turn Lambdas
cannot reach a model there. The emulator suite deploys this module as ``agents/harness_bridge.py``
under the handler names the synthesized template declares, so the state machine, IAM policies and
Lambda environment are unchanged. Like the real handlers, each turn writes its response frame
through ``orchestration.frame_writer`` and records spend on the game's META item.

What a turn does is scripted per test through the ``EMULATOR_TURN_SCENARIO`` environment
variable (JSON; every key is optional):

- ``notReady``: negotiation turns pass instead of declaring readiness.
- ``fail``: ``{stage: [power, ...]}`` raises an infrastructure error for those turns, which the
  state machine's ``Catch`` must handle. Stages are the DEGRADED_EVENT stage names
  (``NEGOTIATION``, ``ORDERS``, ``RETREATS``, ``BUILDS``, ``NARRATION``, ``DIARY``); the narrator
  is the power ``NARRATOR``.
- ``orders``: ``{phase: {power: [order, ...]}}`` submitted by orders, retreats and builds turns;
  a power with no scripted orders submits none.
- ``spendUsdPerOrdersTurn``: cost each orders turn adds to the game's ``totalSpendUsd``.

The scenario's ``startingBoard`` key is not read here: it is consumed by the Engine Lambda (see
``engine_seed.py``) and left out of this environment variable.
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import UTC, datetime
from typing import Any

import boto3

from orchestration.frame_writer import write_frames


class EmulatedInfraFailure(RuntimeError):
    """A scripted infrastructure failure the state machine must catch."""


def negotiation_turn_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    _raise_if_scripted("NEGOTIATION", event["power"])
    ready = not _scenario().get("notReady", False)
    _write(
        event,
        "NEGOTIATION_READY" if ready else "NEGOTIATION_PASS",
        {"power": event["power"], "round": event["round"]},
    )
    return {"written": 1, "ready": ready}


def orders_turn_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    result = _submit_orders("ORDERS", event)
    spend = _scenario().get("spendUsdPerOrdersTurn")
    if spend:
        _record_spend(event["gameId"], str(spend))
    return result


def retreats_turn_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    return _submit_orders("RETREATS", event)


def builds_turn_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    return _submit_orders("BUILDS", event)


def narrator_turn_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    _raise_if_scripted("NARRATION", "NARRATOR")
    phase = event["gameState"]["phase"]
    _write(event, "NARRATION", {"summary": f"Scripted recap before {phase}."})
    return {"narrativeSummary": f"Scripted summary up to {phase}.", "narration": phase}


def diary_turn_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    _raise_if_scripted("DIARY", event["power"])
    _write(event, "DIARY_ENTRY", {"power": event["power"], "summary": "", "plan": ""})
    return {"written": True}


def _submit_orders(stage: str, event: dict[str, Any]) -> dict[str, Any]:
    power = event["power"]
    _raise_if_scripted(stage, power)
    phase = event["gameState"]["phase"]
    orders = _scenario().get("orders", {}).get(phase, {}).get(power, [])
    _write(event, "ORDER_SUBMITTED", {"power": power, "orders": orders})
    return {"power": power, "orders": orders}


def _scenario() -> dict[str, Any]:
    scenario: dict[str, Any] = json.loads(os.environ.get("EMULATOR_TURN_SCENARIO") or "{}")
    return scenario


def _raise_if_scripted(stage: str, power: str) -> None:
    if power in _scenario().get("fail", {}).get(stage, []):
        raise EmulatedInfraFailure(f"Scripted {stage} infrastructure failure for {power}")


def _write(event: dict[str, Any], frame_type: str, payload: dict[str, Any]) -> None:
    write_frames(
        event["gameId"],
        [
            {
                "type": frame_type,
                "phase": event["gameState"]["phase"],
                "timestamp": datetime.now(UTC).isoformat(),
                "payload": payload,
            }
        ],
    )


def _record_spend(game_id: str, cost_usd: str) -> None:
    """Record spend the way ``agents.runtime_bridge.usage`` does: one idempotent transaction."""
    table_name = os.environ["GAMES_TABLE_NAME"]
    game_key = f"GAME#{game_id}"
    boto3.client("dynamodb").transact_write_items(
        TransactItems=[
            {
                "Put": {
                    "TableName": table_name,
                    "Item": {
                        "PK": {"S": game_key},
                        "SK": {"S": f"USAGE#{uuid.uuid4()}"},
                        "costUsd": {"N": cost_usd},
                    },
                    "ConditionExpression": "attribute_not_exists(PK)",
                }
            },
            {
                "Update": {
                    "TableName": table_name,
                    "Key": {"PK": {"S": game_key}, "SK": {"S": "META"}},
                    "UpdateExpression": "ADD totalSpendUsd :cost",
                    "ExpressionAttributeValues": {":cost": {"N": cost_usd}},
                }
            },
        ]
    )
