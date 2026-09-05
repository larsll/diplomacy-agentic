"""Inspect per-power AgentCore Memory events for one Diplomacy game."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Mapping
from typing import Any

import boto3

POWERS = ("AUSTRIA", "ENGLAND", "FRANCE", "GERMANY", "ITALY", "RUSSIA", "TURKEY")


def _agentcore_id(value: str) -> str:
    sanitized = "".join(character if character.isalnum() else "-" for character in value)
    return sanitized.strip("-") or "unknown"


def _ensure_min_length(value: str, minimum_length: int = 33) -> str:
    if len(value) >= minimum_length:
        return value
    return f"{value}-{('X' * (minimum_length - len(value)))}"


def _session_id(game_id: str, power: str) -> str:
    return _ensure_min_length(f"GAME-{_agentcore_id(game_id)}-{_agentcore_id(power)}")


def _actor_id(game_id: str, power: str) -> str:
    return _ensure_min_length(f"GAME-{_agentcore_id(game_id)}-POWER-{power}")


def _decode_message(conversational: Mapping[str, Any]) -> dict[str, Any]:
    content = conversational.get("content", {})
    encoded = content.get("text") if isinstance(content, Mapping) else None
    if not isinstance(encoded, str):
        return {"kind": "conversational", "unparsed": True}
    try:
        decoded = json.loads(encoded)
    except json.JSONDecodeError:
        return {"kind": "conversational", "text": encoded}

    message = decoded.get("message", decoded) if isinstance(decoded, Mapping) else {}
    if not isinstance(message, Mapping):
        return {"kind": "conversational", "unparsed": True}
    role = message.get("role", conversational.get("role", "unknown"))
    blocks = message.get("content", [])
    result: dict[str, Any] = {"kind": "conversational", "role": role}
    texts: list[str] = []
    tools: list[dict[str, Any]] = []
    reasoning: list[dict[str, Any]] = []
    if isinstance(blocks, list):
        for block in blocks:
            if not isinstance(block, Mapping):
                continue
            if "toolUse" in block:
                tools.append({"type": "toolUse", "value": block["toolUse"]})
            elif "toolResult" in block:
                tools.append({"type": "toolResult", "value": block["toolResult"]})
            elif isinstance(block.get("text"), str):
                texts.append(block["text"])
            elif isinstance(block.get("reasoningContent"), Mapping):
                reasoning_text = block["reasoningContent"].get("reasoningText", {})
                if isinstance(reasoning_text, Mapping):
                    text = reasoning_text.get("text", "")
                    signature = reasoning_text.get("signature", "")
                    reasoning.append(
                        {
                            "textOmitted": bool(text),
                            "textCharacterCount": len(text) if isinstance(text, str) else 0,
                            "signatureCharacterCount": (
                                len(signature) if isinstance(signature, str) else 0
                            ),
                            "signatureSha256": (
                                hashlib.sha256(signature.encode()).hexdigest()
                                if isinstance(signature, str) and signature
                                else None
                            ),
                        }
                    )
    if tools:
        result["tools"] = tools
    if reasoning:
        result["assistantReasoning"] = {
            "blockCount": len(reasoning),
            "blocks": reasoning,
        }
    if texts and role == "assistant":
        joined_text = "\n".join(texts)
        result["assistantText"] = {
            "omitted": True,
            "blockCount": len(texts),
            "characterCount": len(joined_text),
            "sha256": hashlib.sha256(joined_text.encode()).hexdigest(),
        }
    elif texts:
        result["text"] = "\n".join(texts)
    return result


def _summarize_payload(payload: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    summaries: list[dict[str, Any]] = []
    for item in payload:
        conversational = item.get("conversational")
        if isinstance(conversational, Mapping):
            summaries.append(_decode_message(conversational))
        else:
            summaries.append({"kind": next(iter(item), "unknown")})
    return summaries


def _memory_id(stack_name: str, logical_id: str, region: str) -> str:
    cloudformation = boto3.client("cloudformation", region_name=region)
    response = cloudformation.describe_stack_resource(
        StackName=stack_name,
        LogicalResourceId=logical_id,
    )
    return str(response["StackResourceDetail"]["PhysicalResourceId"])


def _events_for_power(
    client: Any,
    memory_id: str,
    game_id: str,
    power: str,
) -> list[dict[str, Any]]:
    identifiers = {
        "memoryId": memory_id,
        "sessionId": _session_id(game_id, power),
        "actorId": _actor_id(game_id, power),
    }
    listed: list[dict[str, Any]] = []
    request: dict[str, Any] = {**identifiers, "includePayloads": False, "maxResults": 100}
    while True:
        response = client.list_events(**request)
        listed.extend(response.get("events", []))
        token = response.get("nextToken")
        if not token:
            break
        request["nextToken"] = token

    events = []
    for item in listed:
        event_id = item["eventId"]
        event = client.get_event(eventId=event_id, **identifiers)["event"]
        events.append(
            {
                "eventId": event_id,
                "eventTimestamp": str(event.get("eventTimestamp", "")),
                "branch": event.get("branch", ""),
                "payload": _summarize_payload(event.get("payload", [])),
            }
        )
    return events


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Read AgentCore Memory for every Diplomacy power. Reasoning-only assistant text is "
            "not exposed; event IDs and content metadata remain visible for auditing."
        )
    )
    parser.add_argument("game_id")
    parser.add_argument("--region", default="eu-central-1")
    parser.add_argument("--stack-name", default="AiDiplomacy-Agent-dev")
    parser.add_argument("--memory-logical-id", default="AgentMemory")
    args = parser.parse_args()

    memory_id = _memory_id(args.stack_name, args.memory_logical_id, args.region)
    client = boto3.client("bedrock-agentcore", region_name=args.region)
    output = {
        "gameId": args.game_id,
        "memoryId": memory_id,
        "powers": {
            power: {
                "sessionId": _session_id(args.game_id, power),
                "events": _events_for_power(client, memory_id, args.game_id, power),
            }
            for power in POWERS
        },
    }
    print(json.dumps(output, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
