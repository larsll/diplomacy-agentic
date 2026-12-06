"""toolUse/toolResult message plumbing shared by every *_turn_handler."""

import logging
from typing import Any

from agents.runtime_bridge.client import RuntimeModelInvocation

from ._common import _DEFAULT_MODEL_CALL_TIMEOUT_SECONDS, _log_event
from .client import _invoke_once


def _uniform_error_results(tool_calls: list[dict[str, Any]], detail: str) -> list[dict[str, Any]]:
    """Build an "error" toolResult for every call in a turn, e.g. when none was submit_orders."""
    return [
        {"toolUseId": call["id"], "status": "error", "content": [{"text": detail}]}
        for call in tool_calls
    ]


def _uniform_success_results(
    tool_calls: list[dict[str, Any]], accepted_call_id: str, accepted_text: str
) -> list[dict[str, Any]]:
    """Build a "success" toolResult for every call, crediting the one that was actually applied."""
    return [
        {
            "toolUseId": call["id"],
            "status": "success",
            "content": [
                {"text": accepted_text}
                if call["id"] == accepted_call_id
                else {"text": "Not evaluated: this turn's action already succeeded."}
            ],
        }
        for call in tool_calls
    ]


def _send_confirmation(
    *,
    harness_arn: str,
    game_id: str,
    power: str,
    model_id: str | None,
    provider: str | None = None,
    memory_window_years: int | None = None,
    additional_instructions: str | None = None,
    reasoning_config: dict[str, Any] | None = None,
    tool_calls: list[dict[str, Any]],
    tool_results: list[dict[str, Any]],
    timeout_s: int = _DEFAULT_MODEL_CALL_TIMEOUT_SECONDS,
    model_invocations: list[RuntimeModelInvocation] | None = None,
) -> None:
    """Record a final toolResult without generating another response on direct Runtimes.

    The legacy Harness still invokes its model. The action is already validated, so no failure of
    this call (timeout, throttling, provider stop reason, connection error) may replace it with a
    fallback or make Step Functions re-run the turn; every failure is logged and ignored.
    """
    try:
        _invoke_once(
            harness_arn=harness_arn,
            game_id=game_id,
            power=power,
            model_id=model_id,
            provider=provider,
            memory_window_years=memory_window_years,
            additional_instructions=additional_instructions,
            reasoning_config=reasoning_config,
            messages=_tool_result_message(tool_calls, tool_results),
            timeout_s=timeout_s,
            model_invocations=model_invocations,
            stage="CONFIRMATION",
        )
    except Exception as error:
        _log_event(
            logging.WARNING,
            "Confirmation call failed (ignored; action already validated)",
            gameId=game_id,
            power=power,
            error=repr(error),
        )


def _no_tool_use_correction_message(detail: str) -> list[dict[str, Any]]:
    """Build a corrective turn for when the Harness returned no tool-use content at all.

    Some models (observed: gpt-oss-120b) sometimes describe the intended submit_orders call as
    prose/JSON text instead of invoking it - there's no toolUse block to reply to as a toolResult
    here, so send a plain corrective instruction instead and give the model one more attempt
    rather than spending zero of the configured retry budget on this failure mode.
    """
    return [
        {
            "role": "user",
            "content": [
                {
                    "text": (
                        f"{detail} You must invoke the tool directly via tool-calling - do not "
                        "write the call or its arguments as plain text or inside a code block."
                    )
                }
            ],
        }
    ]


def _continue_messages(
    current_messages: list[dict[str, Any]],
    correction_messages: list[dict[str, Any]],
    *,
    stateless: bool,
) -> list[dict[str, Any]]:
    """Retain context for Runtime retries while preserving Harness session behavior."""
    if stateless:
        return [*current_messages, *correction_messages]
    return correction_messages


def _tool_result_message(
    tool_calls: list[dict[str, Any]], tool_results: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Build one toolUse/toolResult turn pair, without replaying any earlier history.

    The Harness/strands session doesn't reliably have the assistant's toolUse turn recorded
    yet by the time this immediately-following invoke starts (observed as a Bedrock
    ValidationException: "toolResult blocks... exceeds toolUse blocks of previous turn"), so it
    must be replayed here alongside the toolResult - but the earlier context/history the
    session does retain must not be resent, or it ends up duplicated.
    """
    return [
        {
            "role": "assistant",
            "content": [
                {"toolUse": {"toolUseId": call["id"], "name": call["name"], "input": call["input"]}}
                for call in tool_calls
            ],
        },
        {"role": "user", "content": [{"toolResult": result} for result in tool_results]},
    ]
