"""toolUse/toolResult message plumbing shared by every *_turn_handler."""

import logging
from typing import Any

from botocore.exceptions import ClientError

from agents.adapter_types import AgentMalformedOutputError, AgentTimeoutError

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
    tool_calls: list[dict[str, Any]],
    tool_results: list[dict[str, Any]],
    timeout_s: int = _DEFAULT_MODEL_CALL_TIMEOUT_SECONDS,
    phase: str | None = None,
) -> None:
    """Send a final toolResult turn so the Harness session records this turn's outcome.

    Fire-and-forget: the turn's work is already validated and persisted, so a timeout or
    malformed reply here is not fatal to the caller - it would only leave the model's own
    session memory of "did this succeed?" incomplete for its next turn.

    Appends a trailing plain-text instruction not to call a tool: a live probe against a
    deployed Harness showed the streaming `metadata` event (token usage/cost) is only emitted
    when the model's turn stops with `end_turn` - a `tool_use`-terminated turn (the model calling
    another tool in reply) never reports usage at all. Explicitly asking for a plain-text
    acknowledgment reliably steers the model to `end_turn`, which is what makes this confirmation
    call the one place usage/cost can actually be captured for a real turn. This must only be
    appended here, not in `_tool_result_message` itself - that helper's other callers replay an
    error toolResult specifically to ask the model to retry the tool call, and telling it not to
    call a tool there would defeat the retry.
    """
    messages = _tool_result_message(tool_calls, tool_results)
    messages[-1]["content"].append(
        {
            "text": (
                "Successful orders. Do not call any tool or function now - just reply with "
                "a short plain-text acknowledgment."
            )
        }
    )
    try:
        _invoke_once(
            harness_arn=harness_arn,
            game_id=game_id,
            power=power,
            model_id=model_id,
            messages=messages,
            timeout_s=timeout_s,
            phase=phase,
        )
    except (AgentTimeoutError, AgentMalformedOutputError, ClientError) as error:
        # Any failure here (including the harness's streaming "maximum token limit"
        # EventStreamError/ClientError) must never propagate: the caller has already
        # written this turn's frames, so a confirmation-call failure degrading the turn
        # would clobber work that was already valid and persisted.
        _log_event(
            logging.WARNING,
            "Confirmation call failed (ignored; turn already persisted)",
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
