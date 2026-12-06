"""Diary turn handler: invoke, write a DIARY_ENTRY frame, persist."""

from datetime import UTC, datetime
from typing import Any

from agents.adapter_types import AgentMalformedOutputError, AgentTimeoutError
from agents.runtime_bridge.client import RuntimeModelInvocation
from orchestration.frame_writer import write_frames

from ._common import (
    _MAX_DIARY_NARRATOR_RETRY_ATTEMPTS,
    _MIN_DIARY_SUMMARY_LENGTH,
    _additional_instructions,
    _memory_window_years,
    _reasoning_config,
    _timeout_detail,
)
from .client import _invoke_once
from .context import _render_turn_context
from .degrade import _write_diary_degraded
from .messages import (
    _continue_messages,
    _no_tool_use_correction_message,
    _send_confirmation,
    _tool_result_message,
    _uniform_error_results,
    _uniform_success_results,
)
from .token_usage import add_token_usage, start_turn_log


def _diary_turn_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """Run one power's diary turn end-to-end: invoke, write a DIARY_ENTRY frame, persist.

    Best-effort like narrator_turn_handler: a timeout degrades immediately to SKIP, while a
    malformed reply, a missing diary_entry call, or a degenerate near-empty summary (shorter
    than _MIN_DIARY_SUMMARY_LENGTH) is re-asked up to _MAX_DIARY_NARRATOR_RETRY_ATTEMPTS times
    before degrading. A missed diary entry never blocks the game.
    """
    event = {**event, "harnessArn": event.get("runtimeArn") or event["harnessArn"]}
    stateless = False
    game_id = event["gameId"]
    power = event["power"]
    phase = event["gameState"]["phase"]
    timeout_s = event["config"]["timing"]["modelCallTimeoutSeconds"]
    messages: list[dict[str, Any]] = [
        {"role": "user", "content": [{"text": _render_turn_context({**event, "phase": "diary"})}]}
    ]
    model_invocations: list[RuntimeModelInvocation] = start_turn_log()

    for attempt in range(_MAX_DIARY_NARRATOR_RETRY_ATTEMPTS + 1):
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
            return _write_diary_degraded(
                game_id,
                power,
                phase,
                "TIMEOUT",
                _timeout_detail(timeout_s),
                model_invocations=model_invocations,
            )
        except AgentMalformedOutputError as error:
            if attempt == _MAX_DIARY_NARRATOR_RETRY_ATTEMPTS:
                return _write_diary_degraded(
                    game_id,
                    power,
                    phase,
                    "MALFORMED_OUTPUT",
                    str(error),
                    model_invocations=model_invocations,
                )
            messages = _continue_messages(
                messages, _no_tool_use_correction_message(str(error)), stateless=stateless
            )
            continue

        diary_call = next((call for call in tool_calls if call["name"] == "diary_entry"), None)
        if diary_call is None:
            detail = (
                "You did not call diary_entry this turn. Call diary_entry with a brief "
                "summary of what happened this turn and your plan for the next turn."
            )
            if attempt == _MAX_DIARY_NARRATOR_RETRY_ATTEMPTS:
                return _write_diary_degraded(
                    game_id,
                    power,
                    phase,
                    "MALFORMED_OUTPUT",
                    detail,
                    model_invocations=model_invocations,
                )
            messages = _continue_messages(
                messages,
                _tool_result_message(tool_calls, _uniform_error_results(tool_calls, detail)),
                stateless=stateless,
            )
            continue

        # Reject a degenerate near-empty summary (e.g. "." / ":") so it is not persisted as an
        # "empty" diary - the model is re-asked to produce a real sentence.
        summary = str(diary_call["input"].get("summary", "")).strip()
        if len(summary) < _MIN_DIARY_SUMMARY_LENGTH:
            detail = (
                f"Your diary summary was too brief ({len(summary)} characters). Call "
                "diary_entry again with a summary of at least "
                f"{_MIN_DIARY_SUMMARY_LENGTH} characters: what happened this turn and your "
                "plan for the next turn."
            )
            if attempt == _MAX_DIARY_NARRATOR_RETRY_ATTEMPTS:
                return _write_diary_degraded(
                    game_id,
                    power,
                    phase,
                    "MALFORMED_OUTPUT",
                    detail,
                    model_invocations=model_invocations,
                )
            messages = _continue_messages(
                messages,
                _tool_result_message(tool_calls, _uniform_error_results(tool_calls, detail)),
                stateless=stateless,
            )
            continue

        payload: dict[str, Any] = {
            "power": power,
            "summary": diary_call["input"].get("summary", ""),
            "plan": diary_call["input"].get("plan", ""),
        }
        # Without a result the session records the diary_entry call as "Tool was interrupted".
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
            tool_results=_uniform_success_results(tool_calls, diary_call["id"], "Diary recorded."),
            model_invocations=model_invocations,
        )
        add_token_usage(payload, model_invocations)
        write_frames(
            game_id,
            [
                {
                    "type": "DIARY_ENTRY",
                    "phase": phase,
                    "timestamp": datetime.now(UTC).isoformat(),
                    "payload": payload,
                }
            ],
        )
        return {"written": True}
    # Unreachable: the loop above always returns on or before the final attempt.
    return _write_diary_degraded(
        game_id, power, phase, "MALFORMED_OUTPUT", model_invocations=model_invocations
    )
