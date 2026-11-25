"""Validate structured negotiation tool calls from one Harness turn."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from orchestration.frame_writer import write_frames

POWERS = {"AUSTRIA", "ENGLAND", "FRANCE", "GERMANY", "ITALY", "RUSSIA", "TURKEY"}
# Models sometimes address the whole table as "ALL" instead of the canonical "PUBLIC"
# recipient; treat it as an alias rather than rejecting an otherwise-valid broadcast.
_RECIPIENT_ALIASES = {"ALL": "PUBLIC"}


@dataclass
class ToolResult:
    """A Converse-style toolResult, one per toolUse block in the Harness's turn."""

    tool_use_id: str
    status: str  # "success" | "error"
    text: str
    # False for a tolerated misuse (e.g. submit_orders during negotiation) that still counts
    # as valid for this turn - only a genuinely blocking error should discard the turn's
    # frames/readiness and trigger an in-session correction retry.
    blocking: bool = True


@dataclass
class NegotiationTurnResult:
    frames: list[dict[str, Any]]
    ready: bool
    tool_results: list[ToolResult]
    all_valid: bool


def evaluate_negotiation_turn(
    power: str,
    phase: str,
    round_number: int,
    timestamp: str,
    tool_calls: Sequence[Mapping[str, Any]],
    max_messages: int,
) -> NegotiationTurnResult:
    """Validate every tool call from one negotiation turn and build a toolResult for each.

    Every toolUse block from the turn must get a matching toolResult (Converse requires one
    per outstanding tool call), so invalid calls are reported per-call instead of raising - the
    caller feeds these back to the Harness for an in-session correction instead of failing the
    whole turn.
    """
    if power not in POWERS:
        raise ValueError(f"Unknown sending power: {power}")

    frames: list[dict[str, Any]] = []
    ready = False
    tool_results: list[ToolResult] = []
    sent_count = 0

    for tool_call in tool_calls:
        tool_use_id = tool_call["id"]
        tool_name = tool_call.get("name")
        # The intended readiness signal; a no-op otherwise.
        if tool_name == "end_negotiation":
            ready = True
            frames.append(
                {
                    "type": "NEGOTIATION_READY",
                    "phase": phase,
                    "timestamp": timestamp,
                    "payload": {"power": power, "via": tool_name, "round": round_number},
                }
            )
            tool_results.append(
                ToolResult(tool_use_id, "success", "Readiness noted for this round.")
            )
            continue
        if tool_name == "submit_orders":
            # Models sometimes call this out of habit during negotiation; it never submits
            # real orders here, so still treat it as a readiness signal - but flag the
            # misuse back to the model as an error (non-blocking: it doesn't discard the
            # turn or trigger a correction retry) so it learns to call end_negotiation.
            ready = True
            frames.append(
                {
                    "type": "NEGOTIATION_READY",
                    "phase": phase,
                    "timestamp": timestamp,
                    "payload": {"power": power, "via": tool_name, "round": round_number},
                }
            )
            tool_results.append(
                ToolResult(
                    tool_use_id,
                    "error",
                    "submit_orders is invalid during negotiation. Readiness has been noted "
                    "for this round regardless; call end_negotiation instead next time.",
                    blocking=False,
                )
            )
            continue
        if tool_name == "diary_entry":
            # Offered on every Harness turn; only meaningful during the dedicated diary phase.
            tool_results.append(
                ToolResult(tool_use_id, "success", "Not applicable during negotiation; ignored.")
            )
            continue
        if tool_name != "send_messages":
            tool_results.append(
                ToolResult(
                    tool_use_id,
                    "error",
                    f"Unknown tool '{tool_name}'. Valid tools this round: send_messages, "
                    "end_negotiation.",
                )
            )
            continue
        error = _validate_send_messages(power, tool_call.get("input"), max_messages - sent_count)
        if error:
            tool_results.append(ToolResult(tool_use_id, "error", error))
            continue
        messages = tool_call["input"]["messages"]
        sent_count += len(messages)
        for message in messages:
            frames.append(
                {
                    "type": "MESSAGE",
                    "phase": phase,
                    "timestamp": timestamp,
                    "payload": {
                        "from": power,
                        "to": message["to"],
                        "body": message["body"],
                        "round": round_number,
                    },
                }
            )
        tool_results.append(
            ToolResult(tool_use_id, "success", f"{len(messages)} message(s) delivered.")
        )

    all_valid = all(result.status == "success" or not result.blocking for result in tool_results)
    return NegotiationTurnResult(
        frames=frames if all_valid else [],
        ready=ready if all_valid else False,
        tool_results=tool_results,
        all_valid=all_valid,
    )


def _validate_send_messages(power: str, message_input: Any, remaining_budget: int) -> str | None:
    """Return an error string describing what's wrong with a send_messages call, or None."""
    if not isinstance(message_input, Mapping) or not isinstance(
        message_input.get("messages"), list
    ):
        return (
            "send_messages input must be an object with a 'messages' array, e.g. "
            '{"messages": [{"to": "<POWER or PUBLIC>", "body": "<text>"}]}. '
            "If you have nothing to say this round, call end_negotiation instead."
        )
    messages = message_input["messages"]
    messages[:] = [message for message in messages if not _is_placeholder_message(message)]
    if not messages:
        return (
            "send_messages 'messages' array must not be empty. If you have nothing to say "
            "this round, call end_negotiation instead."
        )
    if len(messages) > remaining_budget:
        return (
            f"You sent {len(messages)} message(s) but only {remaining_budget} remain this "
            "round. Resubmit send_messages with fewer messages."
        )
    for index, message in enumerate(messages):
        if not isinstance(message, Mapping):
            return f"messages[{index}] must be an object with 'to' and 'body'."
        message_map = dict[str, Any](message)
        recipient_value = message_map.get("to")
        recipient = _RECIPIENT_ALIASES.get(str(recipient_value), recipient_value)
        body = message_map.get("body")
        if recipient not in POWERS | {"PUBLIC"} or recipient == power:
            return (
                f"messages[{index}] has an invalid recipient: {recipient_value!r}. 'to' must be "
                f"one of: {', '.join(sorted(POWERS - {power}))}, PUBLIC."
                + _message_shape_hint(index, message_map)
            )
        if not isinstance(body, str) or not body.strip():
            return f"messages[{index}] must have a non-empty 'body'." + (
                _message_shape_hint(index, message_map)
            )
        # Normalize the alias in place so the caller doesn't need to redo this resolution.
        message_map["to"] = recipient
        messages[index] = message_map
    return None


def _is_placeholder_message(message: Any) -> bool:
    """True for a junk entry with no recipient and no body, e.g. {"to": "", "body": ""}.

    Observed in game 040994d5: England's model prefixed real messages with such an entry.
    """
    if not isinstance(message, Mapping) or "to" not in message or set(message) - {"to", "body"}:
        return False
    recipient = str(message.get("to") or "").strip(" :")
    body = message.get("body")
    return not recipient and (body is None or (isinstance(body, str) and not body.strip()))


def _message_shape_hint(index: int, message: Mapping[str, Any]) -> str:
    """Spell out the message fields when the model used other field names.

    Observed (Kimi K2.6 on Ollama Cloud, game f40003d1): models that do not see the nested
    schema guess `recipient`/`content`; naming only the missing field leaves them guessing.
    """
    unknown = sorted(str(key) for key in message if key not in ("to", "body"))
    if not unknown and "to" in message and "body" in message:
        return ""
    used = ""
    if unknown:
        used = f" messages[{index}] used unknown field(s) {', '.join(map(repr, unknown))}."
    return (
        f"{used} Each message must be an object using only 'to' (a power name or PUBLIC) and "
        "'body' (the message text)."
    )


def build_pass_frame(
    power: str,
    phase: str,
    round_number: int,
    timestamp: str,
    tool_calls: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Frame for a valid negotiation turn that sent no message and signalled no readiness.

    Such a turn (e.g. only an ignored ``diary_entry`` call) would otherwise write nothing, losing
    the turn's token usage and leaving the replay silent about why the power said nothing.
    """
    return {
        "type": "NEGOTIATION_PASS",
        "phase": phase,
        "timestamp": timestamp,
        "payload": {
            "power": power,
            "round": round_number,
            "tools": [str(tool_call.get("name")) for tool_call in tool_calls],
        },
    }


def lambda_handler(event: Mapping[str, Any], _context: Any) -> dict[str, int | bool]:
    """Legacy single-Task entry point: validate a negotiation turn and persist frames."""
    result = evaluate_negotiation_turn(
        power=event["power"],
        phase=event["phase"],
        round_number=event.get("round", 1),
        timestamp=event["timestamp"],
        tool_calls=event["toolCalls"],
        max_messages=event["maxMessages"],
    )
    if not result.all_valid:
        errors = "; ".join(r.text for r in result.tool_results if r.status == "error")
        raise ValueError(errors)
    write_frames(event["gameId"], result.frames)
    written = sum(1 for frame in result.frames if frame["type"] == "MESSAGE")
    return {"written": written, "ready": result.ready}
