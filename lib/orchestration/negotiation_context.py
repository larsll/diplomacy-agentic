"""Load private inbox and public press for one power's negotiation turn."""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any

import boto3
from boto3.dynamodb.conditions import Attr, Key

from orchestration.negotiation_writer import POWERS


def lambda_handler(event: Mapping[str, Any], _context: Any) -> dict[str, Any]:
    """Return replay-ordered messages visible to the requested power."""
    return {
        "messages": load_inbox(
            event["gameId"], event["power"], event["phase"], event.get("round", 1)
        )
    }


def load_inbox(game_id: str, power: str, phase: str, round_number: int) -> list[dict[str, str]]:
    """Return the previous round's messages visible to the requested power.

    Scoped to the immediately preceding negotiation round of the current phase - the
    Harness session already has every earlier round's messages from when they were first
    shown, so re-sending the whole phase's history every round would just duplicate it.
    Round 1 has no preceding round, so it always returns no messages.
    """
    if power not in POWERS:
        raise ValueError(f"Unknown receiving power: {power}")
    previous_round = round_number - 1
    if previous_round < 1:
        return []

    return load_messages_for_round(game_id, power, phase, previous_round)


def load_messages_for_round(
    game_id: str, power: str, phase: str, round_number: int
) -> list[dict[str, str]]:
    """Return one round's messages visible to the requested power."""
    if power not in POWERS:
        raise ValueError(f"Unknown receiving power: {power}")
    if round_number < 1:
        return []

    table = boto3.resource("dynamodb").Table(os.environ["FRAMES_TABLE_NAME"])
    query: dict[str, Any] = {
        "KeyConditionExpression": Key("PK").eq(f"GAME#{game_id}"),
        "FilterExpression": Attr("type").eq("MESSAGE")
        & Attr("phase").eq(phase)
        & Attr("payload.round").eq(round_number)
        & Attr("payload.to").is_in([power, "PUBLIC"]),
    }
    messages: list[dict[str, str]] = []
    while True:
        response = table.query(**query)
        for item in response["Items"]:
            payload = item["payload"]
            messages.append(
                {
                    "from": payload["from"],
                    "to": payload["to"],
                    "body": payload["body"],
                }
            )
        if "LastEvaluatedKey" not in response:
            break
        query["ExclusiveStartKey"] = response["LastEvaluatedKey"]
    return messages


def diary_recorded(game_id: str, power: str, phase: str) -> bool:
    """Whether the power's diary turn for the phase now starting was recorded.

    The diary prompt carries the resolved game state and order outcomes, so a power whose diary
    succeeded already has them in its session history when negotiation round 1 begins.
    """
    if power not in POWERS:
        raise ValueError(f"Unknown receiving power: {power}")
    table = boto3.resource("dynamodb").Table(os.environ["FRAMES_TABLE_NAME"])
    query: dict[str, Any] = {
        "KeyConditionExpression": Key("PK").eq(f"GAME#{game_id}"),
        "FilterExpression": Attr("type").eq("DIARY_ENTRY")
        & Attr("phase").eq(phase)
        & Attr("payload.power").eq(power),
        "ProjectionExpression": "SK",
    }
    while True:
        response = table.query(**query)
        if response["Items"]:
            return True
        if "LastEvaluatedKey" not in response:
            return False
        query["ExclusiveStartKey"] = response["LastEvaluatedKey"]
