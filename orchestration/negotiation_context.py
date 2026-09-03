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
    return {"messages": load_inbox(event["gameId"], event["power"])}


def load_inbox(game_id: str, power: str) -> list[dict[str, str]]:
    """Return replay-ordered messages visible to the requested power."""
    if power not in POWERS:
        raise ValueError(f"Unknown receiving power: {power}")

    table = boto3.resource("dynamodb").Table(os.environ["FRAMES_TABLE_NAME"])
    query: dict[str, Any] = {
        "KeyConditionExpression": Key("PK").eq(f"GAME#{game_id}"),
        "FilterExpression": Attr("type").eq("MESSAGE")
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
