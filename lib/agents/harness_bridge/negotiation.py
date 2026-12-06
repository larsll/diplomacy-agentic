"""Negotiation-phase turn handler: load inbox, invoke, validate, persist."""

from datetime import UTC, datetime
from typing import Any

from agents.adapter_types import AgentMalformedOutputError, AgentTimeoutError
from agents.runtime_bridge.client import RuntimeModelInvocation
from orchestration.frame_writer import write_frames
from orchestration.negotiation_context import diary_recorded, load_inbox
from orchestration.negotiation_writer import build_pass_frame, evaluate_negotiation_turn

from ._common import (
    _MAX_TOOL_CORRECTION_ATTEMPTS,
    _additional_instructions,
    _memory_window_years,
    _reasoning_config,
    _timeout_detail,
)
from .client import _invoke_once
from .context import _render_turn_context
from .degrade import _write_negotiation_degraded
from .messages import (
    _continue_messages,
    _no_tool_use_correction_message,
    _send_confirmation,
    _tool_result_message,
)
from .token_usage import add_token_usage, start_turn_log


def _negotiation_turn_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """Run one power's negotiation turn end-to-end: load inbox, invoke, validate, persist.

    Consolidates what was previously three chained Step Functions Tasks (load context, invoke
    Harness, write messages) into one Lambda invocation, and replaces the old "raise on any
    malformed tool call" behavior with a proper Converse toolResult loop: an invalid
    send_messages/unknown tool call gets fed back to the Harness in the same session so it can
    correct itself, instead of failing the whole turn on the first mistake.
    """
    event = {**event, "harnessArn": event.get("runtimeArn") or event["harnessArn"]}
    stateless = False
    game_id = event["gameId"]
    power = event["power"]
    phase = event["gameState"]["phase"]
    round_number = event.get("round", 1)
    max_messages = event["config"]["timing"]["maxMessagesPerAgentPerRound"]
    timeout_s = event["config"]["timing"]["modelCallTimeoutSeconds"]
    inbox = load_inbox(game_id, power, phase, round_number)
    # Only round 1 re-shows the board, so only it needs to know whether the diary already did.
    already_shown = round_number == 1 and diary_recorded(game_id, power, phase)
    messages: list[dict[str, Any]] = [
        {
            "role": "user",
            "content": [
                {
                    "text": _render_turn_context(
                        {**event, "inbox": inbox, "diaryRecorded": already_shown}
                    )
                }
            ],
        }
    ]
    model_invocations: list[RuntimeModelInvocation] = start_turn_log()

    for attempt in range(_MAX_TOOL_CORRECTION_ATTEMPTS + 1):
        try:
            tool_calls = _invoke_once(
                harness_arn=event["harnessArn"],
                game_id=game_id,
                power=power,
                model_id=event.get("modelId"),
                provider=event.get("provider"),
                memory_window_years=_memory_window_years(event),
                additional_instructions=_additional_instructions(event),
                reasoning_config=_reasoning_config(event),
                messages=messages,
                timeout_s=timeout_s,
                model_invocations=model_invocations,
            )
        except AgentTimeoutError:
            return _write_negotiation_degraded(
                game_id,
                power,
                phase,
                "TIMEOUT",
                _timeout_detail(timeout_s),
                model_invocations=model_invocations,
                round_number=round_number,
            )
        except AgentMalformedOutputError as error:
            if attempt == _MAX_TOOL_CORRECTION_ATTEMPTS:
                return _write_negotiation_degraded(
                    game_id,
                    power,
                    phase,
                    "MALFORMED_OUTPUT",
                    str(error),
                    model_invocations=model_invocations,
                    round_number=round_number,
                )
            messages = _continue_messages(
                messages, _no_tool_use_correction_message(str(error)), stateless=stateless
            )
            continue

        timestamp = datetime.now(UTC).isoformat()
        result = evaluate_negotiation_turn(
            power, phase, round_number, timestamp, tool_calls, max_messages
        )
        if result.all_valid:
            _send_confirmation(
                harness_arn=event["harnessArn"],
                game_id=game_id,
                power=power,
                model_id=event.get("modelId"),
                provider=event.get("provider"),
                memory_window_years=_memory_window_years(event),
                additional_instructions=_additional_instructions(event),
                reasoning_config=_reasoning_config(event),
                timeout_s=timeout_s,
                tool_calls=tool_calls,
                tool_results=[
                    {
                        "toolUseId": tool_result.tool_use_id,
                        "status": tool_result.status,
                        "content": [{"text": tool_result.text}],
                    }
                    for tool_result in result.tool_results
                ],
                model_invocations=model_invocations,
            )
            frames = result.frames or [
                build_pass_frame(power, phase, round_number, timestamp, tool_calls)
            ]
            for frame in frames:
                add_token_usage(frame["payload"], model_invocations)
            write_frames(game_id, frames)
            written = sum(1 for frame in result.frames if frame["type"] == "MESSAGE")
            return {"written": written, "ready": result.ready}
        if attempt == _MAX_TOOL_CORRECTION_ATTEMPTS:
            detail = "; ".join(r.text for r in result.tool_results if r.status == "error")
            return _write_negotiation_degraded(
                game_id,
                power,
                phase,
                "MALFORMED_OUTPUT",
                detail,
                model_invocations=model_invocations,
                round_number=round_number,
            )
        # The Harness/strands session doesn't reliably persist the assistant's toolUse turn
        # before this immediately-following invoke, so it must be replayed alongside the
        # toolResult - but not the earlier context/history, which the session does retain.
        messages = _continue_messages(
            messages,
            _tool_result_message(
                tool_calls,
                [
                    {
                        "toolUseId": tool_result.tool_use_id,
                        "status": tool_result.status,
                        "content": [{"text": tool_result.text}],
                    }
                    for tool_result in result.tool_results
                ],
            ),
            stateless=stateless,
        )
    # Unreachable: the loop above always returns on or before the final attempt.
    raise AssertionError("negotiation_turn_handler loop exited without returning")
