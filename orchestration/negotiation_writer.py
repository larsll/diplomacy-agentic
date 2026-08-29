"""Validate and persist structured negotiation messages from one Harness turn."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from orchestration.frame_writer import write_frames

POWERS = {"AUSTRIA", "ENGLAND", "FRANCE", "GERMANY", "ITALY", "RUSSIA", "TURKEY"}
# Models sometimes address the whole table as "ALL" instead of the canonical "PUBLIC"
# recipient; treat it as an alias rather than rejecting an otherwise-valid broadcast.
_RECIPIENT_ALIASES = {"ALL": "PUBLIC"}


def lambda_handler(event: Mapping[str, Any], _context: Any) -> dict[str, int | bool]:
    """Write negotiation messages and report whether the power submitted orders."""
    power = event["power"]
    if power not in POWERS:
        raise ValueError(f"Unknown sending power: {power}")

    tool_calls = event["toolCalls"]
    max_messages = event["maxMessages"]

    frames = []
    ready_frames = []
    ready = False
    for tool_call in tool_calls:
        tool_name = tool_call.get("name")
        # end_negotiation is the intended readiness signal; submit_orders is still accepted
        # here (models sometimes call it out of habit) but during negotiation it never
        # submits real orders, so treat it the same as end_negotiation.
        if tool_name in ("end_negotiation", "submit_orders"):
            ready = True
            ready_frames.append(
                {
                    "type": "NEGOTIATION_READY",
                    "phase": event["phase"],
                    "timestamp": event["timestamp"],
                    "payload": {"power": power, "via": tool_name},
                }
            )
            continue
        if tool_name == "diary_entry":
            # Offered on every Harness turn; only meaningful during the dedicated diary phase.
            continue
        if tool_name != "send_message":
            raise ValueError(f"Negotiation turn returned an unknown tool call: {tool_name}")
        message = tool_call.get("input")
        if not isinstance(message, Mapping):
            raise ValueError("send_message input must be an object")
        recipient = message.get("to")
        recipient = _RECIPIENT_ALIASES.get(recipient, recipient)
        body = message.get("body")
        if recipient not in POWERS | {"PUBLIC"} or recipient == power:
            raise ValueError(f"Invalid message recipient: {recipient}")
        if not isinstance(body, str) or not body.strip():
            raise ValueError("Message body must be non-empty")
        frames.append(
            {
                "type": "MESSAGE",
                "phase": event["phase"],
                "timestamp": event["timestamp"],
                "payload": {"from": power, "to": recipient, "body": body},
            }
        )
    if len(frames) > max_messages:
        raise ValueError("Harness returned more messages than the configured limit")

    write_frames(event["gameId"], frames + ready_frames)
    return {"written": len(frames), "ready": ready}
