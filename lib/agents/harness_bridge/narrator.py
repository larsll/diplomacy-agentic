"""Narrator turn handler: invoke, write a NARRATION frame, persist."""

from datetime import UTC, datetime
from typing import Any

from agents.adapter_types import AgentMalformedOutputError, AgentTimeoutError
from agents.runtime_bridge.client import RuntimeModelInvocation
from orchestration.frame_writer import write_frames

from ._common import (
    _MAX_DIARY_NARRATOR_RETRY_ATTEMPTS,
    _MIN_NARRATION_FIELD_LENGTH,
    _timeout_detail,
)
from .client import _invoke_once
from .context import _render_narration_recap, _render_turn_context
from .degrade import _write_narrator_degraded
from .messages import (
    _continue_messages,
    _no_tool_use_correction_message,
    _send_confirmation,
    _tool_result_message,
    _uniform_error_results,
    _uniform_success_results,
)
from .token_usage import ModelInvocationLog, add_token_usage


def _narrator_turn_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """Run the narrator's turn end-to-end: invoke, write a NARRATION frame, persist.

    Mirrors the other *_turn_handlers: a timeout is resolved immediately into a DEGRADED_EVENT
    frame, while a malformed reply or a missing narrate call is re-asked up to
    _MAX_DIARY_NARRATOR_RETRY_ATTEMPTS times before degrading to SKIP. The game's running
    narrative summary carries forward unchanged on any failure.

    The narrator fires at the start of each season (recapping the season that just ended and
    setting the stage for the one about to begin). The success path returns both the updated
    running summary (``narrativeSummary``) and a readable recap (``narration``) that the
    negotiation turns for the new season inject into each power's context, so agents plan with
    the same picture a viewer just saw.
    """
    event = {**event, "harnessArn": event.get("runtimeArn") or event["harnessArn"]}
    # The Runtime keeps no narrator session, so each retry replays the full context.
    stateless = True
    game_id = event["gameId"]
    phase = event["gameState"]["phase"]
    timeout_s = event["config"]["timing"]["modelCallTimeoutSeconds"]
    previous_summary = event.get("previousSummary") or ""
    messages: list[dict[str, Any]] = [
        {"role": "user", "content": [{"text": _render_turn_context({**event, "phase": "narrate"})}]}
    ]
    model_invocations: list[RuntimeModelInvocation] = ModelInvocationLog()

    for attempt in range(_MAX_DIARY_NARRATOR_RETRY_ATTEMPTS + 1):
        try:
            tool_calls = _invoke_once(
                harness_arn=event["harnessArn"],
                game_id=game_id,
                power="NARRATOR",
                model_id=event.get("modelId"),
                provider=event.get("provider"),
                messages=messages,
                timeout_s=timeout_s,
                model_invocations=model_invocations,
            )
        except AgentTimeoutError:
            return _write_narrator_degraded(
                game_id,
                phase,
                "TIMEOUT",
                previous_summary,
                _timeout_detail(timeout_s),
                model_invocations=model_invocations,
            )
        except AgentMalformedOutputError as error:
            if attempt == _MAX_DIARY_NARRATOR_RETRY_ATTEMPTS:
                return _write_narrator_degraded(
                    game_id,
                    phase,
                    "MALFORMED_OUTPUT",
                    previous_summary,
                    str(error),
                    model_invocations=model_invocations,
                )
            messages = _continue_messages(
                messages, _no_tool_use_correction_message(str(error)), stateless=stateless
            )
            continue

        narrate_call = next((call for call in tool_calls if call["name"] == "narrate"), None)
        if narrate_call is None:
            detail = (
                "You did not call narrate this turn. Call narrate with an overview of the "
                "season that just ended, per-country notes, opportunities, and a summary."
            )
            if attempt == _MAX_DIARY_NARRATOR_RETRY_ATTEMPTS:
                return _write_narrator_degraded(
                    game_id,
                    phase,
                    "MALFORMED_OUTPUT",
                    previous_summary,
                    detail,
                    model_invocations=model_invocations,
                )
            messages = _continue_messages(
                messages,
                _tool_result_message(tool_calls, _uniform_error_results(tool_calls, detail)),
                stateless=stateless,
            )
            continue

        narrate_input = narrate_call["input"]
        # Reject a degenerate near-empty overview/summary (e.g. "." / "") the same way
        # diary_turn_handler does - it would otherwise carry forward as the running
        # narrativeSummary and be injected into every power's next negotiation-round prompt.
        overview = str(narrate_input.get("overview", "")).strip()
        summary = str(narrate_input.get("summary", "")).strip()
        if (
            len(overview) < _MIN_NARRATION_FIELD_LENGTH
            or len(summary) < _MIN_NARRATION_FIELD_LENGTH
        ):
            detail = (
                "Your narration was too brief. Call narrate again with a substantive overview "
                f"and summary (each at least {_MIN_NARRATION_FIELD_LENGTH} characters) of the "
                "season that just ended."
            )
            if attempt == _MAX_DIARY_NARRATOR_RETRY_ATTEMPTS:
                return _write_narrator_degraded(
                    game_id,
                    phase,
                    "MALFORMED_OUTPUT",
                    previous_summary,
                    detail,
                    model_invocations=model_invocations,
                )
            messages = _continue_messages(
                messages,
                _tool_result_message(tool_calls, _uniform_error_results(tool_calls, detail)),
                stateless=stateless,
            )
            continue

        payload = {
            "overview": narrate_input.get("overview"),
            "countries": narrate_input.get("countries", []),
            "opportunities": narrate_input.get("opportunities", []),
            "summary": narrate_input.get("summary"),
        }
        # Without a result the session records the narrate call as "Tool was interrupted".
        _send_confirmation(
            harness_arn=event["harnessArn"],
            game_id=game_id,
            power="NARRATOR",
            model_id=event.get("modelId"),
            provider=event.get("provider"),
            timeout_s=timeout_s,
            tool_calls=tool_calls,
            tool_results=_uniform_success_results(
                tool_calls, narrate_call["id"], "Narration recorded."
            ),
            model_invocations=model_invocations,
        )
        add_token_usage(payload, model_invocations)
        write_frames(
            game_id,
            [
                {
                    "type": "NARRATION",
                    "phase": phase,
                    "timestamp": datetime.now(UTC).isoformat(),
                    "payload": payload,
                }
            ],
        )
        return {
            "narrativeSummary": narrate_input.get("summary") or previous_summary,
            "narration": _render_narration_recap(payload),
        }
    # Unreachable: the loop above always returns on or before the final attempt.
    return _write_narrator_degraded(
        game_id,
        phase,
        "MALFORMED_OUTPUT",
        previous_summary,
        model_invocations=model_invocations,
    )
