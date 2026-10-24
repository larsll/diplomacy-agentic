"""Session-backed AgentCore Runtime entrypoint for Diplomacy turns."""

import asyncio
import json
import logging
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import openai
from attempts import collect_model_attempts, exclude_model_attempts, observe_model
from bedrock_agentcore.runtime import BedrockAgentCoreApp
from bedrock_agentcore.runtime.context import RequestContext
from botocore.exceptions import ClientError
from memory.session import get_memory_session_manager
from model import api_format, inject_rules, load_model, system_prompt_content
from protocol import RuntimeRequest, parse_request, response_json
from strands import Agent, tool
from strands.agent.conversation_manager.summarizing_conversation_manager import (
    SummarizingConversationManager,
)
from strands.types.exceptions import (
    ConcurrencyException,
    MaxTokensReachedException,
    ModelThrottledException,
)

from engine.map_render import render_static_map

app = BedrockAgentCoreApp()
_BUNDLED_PROMPTS = Path(__file__).parent / "prompts"
_PROMPTS = (
    _BUNDLED_PROMPTS
    if _BUNDLED_PROMPTS.exists()
    else Path(__file__).parents[2] / "lib" / "agents" / "prompts"
)
_BUNDLED_SCHEMAS = Path(__file__).parent / "schemas"
_SCHEMAS = (
    _BUNDLED_SCHEMAS
    if _BUNDLED_SCHEMAS.exists()
    else Path(__file__).parents[2] / "lib" / "agents" / "schema"
)
_INLINE_FUNCTION_NAMES = {
    "submit_orders",
    "send_messages",
    "end_negotiation",
    "diary_entry",
    "narrate",
}
# Bedrock reports these both as API errors and, mid-stream, as lower-camel EventStreamError codes.
_UNAVAILABLE_ERROR_CODES = {
    "serviceunavailableexception",
    "throttlingexception",
    "modelnotreadyexception",
    "internalserverexception",
}
# Finish before the caller's own timeout so a stalled stream never outlives the request.
_DEADLINE_MARGIN_SECONDS = 5
_RETRY_PERSISTENCE_TIMEOUT_SECONDS = 1.0
_RESPONSE_MARGIN_SECONDS = 1


def _is_model_unavailable(error: Exception) -> bool:
    # ConcurrencyException: an abandoned call is still holding this session's agent.
    if isinstance(error, ModelThrottledException | ConcurrencyException):
        return True
    if isinstance(error, ClientError):
        code = str(error.response.get("Error", {}).get("Code", ""))
        return code.lower() in _UNAVAILABLE_ERROR_CODES
    return isinstance(
        error, openai.RateLimitError | openai.InternalServerError | openai.APIConnectionError
    )


def _repeats_unanswered_message(agent_messages: Any, prompt: object) -> bool:
    if not isinstance(prompt, list) or not prompt or not agent_messages:
        return False
    last, incoming = agent_messages[-1], prompt[-1]
    return bool(
        last.get("role") == "user"
        and incoming.get("role") == "user"
        and last.get("content") == incoming.get("content")
    )


def _tool_input_schema(schema_file: str, tool_name: str) -> dict[str, Any]:
    definitions = json.loads((_SCHEMAS / schema_file).read_text(encoding="utf-8"))
    definition = next(item for item in definitions if item["name"] == tool_name)
    return {"json": definition["inputSchema"]}


def _system_prompt(*, inject_rules: bool = True) -> str:
    role = os.environ["DIPLOMACY_ROLE"]
    if role == "NARRATOR":
        return (_PROMPTS / "narrator_prompt.md").read_text(encoding="utf-8").strip()
    persona = (_PROMPTS / "persona_template.md").read_text(encoding="utf-8").strip()
    map_block = f"Map adjacency:\n{render_static_map()}"
    if not inject_rules:
        return f"{persona.replace('{power}', role)}\n\n{map_block}"
    rules = (_PROMPTS / "rules_layer.md").read_text(encoding="utf-8").strip()
    return f"{rules}\n\n{persona.replace('{power}', role)}\n\n{map_block}"


def _tool_names() -> set[str]:
    return set(os.environ["DIPLOMACY_TOOL_NAMES"].split(","))


def _inline_tools() -> list[Any]:
    def inline_only() -> str:
        raise RuntimeError("inline tools must be returned to the caller, not executed locally")

    @tool(inputSchema=_tool_input_schema("actions.json", "submit_orders"))
    def submit_orders(orders: list[dict[str, Any]]) -> str:
        """Submit the power's orders for the current phase."""
        return inline_only()

    @tool(inputSchema=_tool_input_schema("actions.json", "send_messages"))
    def send_messages(messages: list[dict[str, str]]) -> str:
        """Send one or more private or public negotiation messages."""
        return inline_only()

    @tool(inputSchema=_tool_input_schema("actions.json", "end_negotiation"))
    def end_negotiation() -> str:
        """Signal that negotiation is complete for this round."""
        return inline_only()

    @tool(inputSchema=_tool_input_schema("actions.json", "diary_entry"))
    def diary_entry(summary: str, plan: str) -> str:
        """Record a private diary entry and plan."""
        return inline_only()

    @tool(inputSchema=_tool_input_schema("narrator_actions.json", "narrate"))
    def narrate(
        overview: str,
        countries: list[dict[str, str]],
        opportunities: list[str],
        summary: str,
    ) -> str:
        """Write a season recap and updated running narrative."""
        return inline_only()

    all_tools = {
        "submit_orders": submit_orders,
        "send_messages": send_messages,
        "end_negotiation": end_negotiation,
        "diary_entry": diary_entry,
        "narrate": narrate,
    }
    return [candidate for name, candidate in all_tools.items() if name in _tool_names()]


def _has_inline_function_call(messages: Any) -> bool:
    """Return True if messages contains an assistant toolUse for an inline function tool."""
    if not isinstance(messages, list):
        return False
    for message in messages:
        if message.get("role") == "assistant":
            for block in message.get("content", []):
                if (
                    isinstance(block, dict)
                    and block.get("toolUse", {}).get("name") in _INLINE_FUNCTION_NAMES
                ):
                    return True
    return False


def _inline_function_calls(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not _has_inline_function_call(messages):
        return []
    return [
        {
            "id": tool_use["toolUseId"],
            "name": tool_use["name"],
            "input": tool_use["input"],
        }
        for message in messages
        if message.get("role") == "assistant"
        for block in message.get("content", [])
        if isinstance(block, dict)
        and (tool_use := block.get("toolUse")) is not None
        and tool_use.get("name") in _INLINE_FUNCTION_NAMES
    ]


class _TurnConversationManager(SummarizingConversationManager):
    def reduce_context(self, agent: Agent, e: Exception | None = None, **kwargs: Any) -> None:
        # Automatic summaries use the same model but are not retries of the turn request.
        with exclude_model_attempts():
            super().reduce_context(agent, e, **kwargs)


def _make_conversation_manager() -> SummarizingConversationManager:
    return _TurnConversationManager(preserve_recent_messages=10)


def agent_factory() -> Any:
    cache: dict[str, tuple[str, Agent]] = {}

    def get_or_create_agent(session_id: str, actor_id: str, model_id: str) -> Agent:
        key = f"{session_id}/{actor_id}"
        if key not in cache:
            agent = Agent(
                model=observe_model(load_model(model_id), model_id),
                session_manager=get_memory_session_manager(session_id, actor_id),
                conversation_manager=_make_conversation_manager(),
                system_prompt=system_prompt_content(
                    _system_prompt(inject_rules=inject_rules(model_id)), model_id
                ),
                tools=_inline_tools(),
                checkpointing=True,
            )
            cache[key] = (model_id, agent)
        bound_model_id, agent = cache[key]
        if bound_model_id != model_id:
            raise ValueError(
                f"session {key} is bound to model {bound_model_id!r}, not {model_id!r}"
            )
        return agent

    return get_or_create_agent


get_or_create_agent = agent_factory()
_RETRY_STATE_KEY = "diplomacy_model_retry"


def _resume_retry_reason(agent: Any, request: RuntimeRequest) -> str | None:
    """Only an explicitly recorded failure can classify a replayed logical request."""
    reason = request.retry_reason
    try:
        pending = agent.state.get(_RETRY_STATE_KEY)
        if (
            isinstance(pending, dict)
            and pending.get("logicalTurnId") == request.logical_turn_id
            and pending.get("retryReason") == "TECHNICAL"
        ):
            reason = reason or "TECHNICAL"
        agent.state.delete(_RETRY_STATE_KEY)
    except Exception:
        logging.getLogger(__name__).warning("Retry telemetry state unavailable", exc_info=True)
    return reason


async def _record_unavailable_retry(
    agent: Any, request: RuntimeRequest, started_at: float | None = None
) -> None:
    """Persist a structured marker through the existing private session, best effort."""
    try:
        agent.state.set(
            _RETRY_STATE_KEY,
            {"logicalTurnId": request.logical_turn_id, "retryReason": "TECHNICAL"},
        )
        manager = getattr(agent, "_session_manager", None)
        budget = _RETRY_PERSISTENCE_TIMEOUT_SECONDS
        if request.timeout_seconds is not None and started_at is not None:
            budget = min(
                budget,
                request.timeout_seconds
                - (time.monotonic() - started_at)
                - _RESPONSE_MARGIN_SECONDS,
            )
        if manager is not None and budget > 0:
            await asyncio.wait_for(asyncio.to_thread(manager.sync_agent, agent), timeout=budget)
    except Exception:
        logging.getLogger(__name__).warning(
            "Retry telemetry state persistence failed", exc_info=True
        )


def _tool_result_message(prompt: object) -> dict[str, Any] | None:
    if not isinstance(prompt, list) or not prompt:
        return None
    message = prompt[-1]
    if message.get("role") != "user":
        return None
    content = message.get("content")
    if not isinstance(content, list) or not content:
        return None
    is_tool_result = all(isinstance(block, dict) and "toolResult" in block for block in content)
    return message if is_tool_result else None


def _usage_from_event(event: object, started_at: float, model_id: str) -> dict[str, Any] | None:
    if not isinstance(event, dict):
        return None
    metadata = event.get("metadata")
    if not isinstance(metadata, dict):
        return None
    usage = metadata.get("usage")
    if not isinstance(usage, dict):
        return None
    fields = {
        "inputTokens": usage.get("inputTokens", 0),
        "outputTokens": usage.get("outputTokens", 0),
        "cacheReadInputTokens": usage.get("cacheReadInputTokens", 0),
        "cacheWriteInputTokens": usage.get("cacheWriteInputTokens", 0),
    }
    if not all(isinstance(value, int) and value >= 0 for value in fields.values()):
        return None
    if api_format(model_id) == "converse_stream":
        # Converse excludes cached tokens from inputTokens; callers expect them as a subset.
        fields["inputTokens"] += fields["cacheReadInputTokens"] + fields["cacheWriteInputTokens"]
    metrics = metadata.get("metrics", {})
    latency_ms = metrics.get("latencyMs") if isinstance(metrics, dict) else None
    fields["latencyMs"] = (
        latency_ms
        if isinstance(latency_ms, int) and latency_ms >= 0
        else int((time.monotonic() - started_at) * 1000)
    )
    fields["invocationId"] = str(uuid.uuid4())
    fields["modelId"] = model_id
    return fields


async def _run_turn(request: RuntimeRequest, session_id: str) -> str:
    text_output: list[str] = []
    model_invocations: list[dict[str, Any]] = []
    model_attempts: list[dict[str, str]] = []
    model_id = request.model_id or os.environ["DIPLOMACY_MODEL_ID"]
    agent = get_or_create_agent(session_id, request.actor_id, model_id)
    prompt: str | list[dict[str, Any]] | None = request.prompt
    tool_result = _tool_result_message(prompt)
    awaiting_tool_result = agent.messages and _has_inline_function_call([agent.messages[-1]])
    if request.stage == "CONFIRMATION":
        if tool_result is None:
            raise ValueError("Confirmation requires a toolResult message")
        if (
            agent.messages
            and agent.messages[-1].get("role") == tool_result["role"]
            and agent.messages[-1].get("content") == tool_result["content"]
        ):
            return response_json(
                tool_calls=[], text_output="", model_invocations=[], model_attempts=[]
            )
        if not awaiting_tool_result:
            raise ValueError("Confirmation requires a pending tool call")
        pending_ids = {
            block["toolUse"]["toolUseId"]
            for block in agent.messages[-1]["content"]
            if "toolUse" in block
        }
        result_ids = [block["toolResult"]["toolUseId"] for block in tool_result["content"]]
        if len(result_ids) != len(pending_ids) or set(result_ids) != pending_ids:
            raise ValueError("Confirmation toolResult IDs must match pending tool calls")
        await agent._append_messages(tool_result)
        return response_json(tool_calls=[], text_output="", model_invocations=[], model_attempts=[])
    if tool_result is not None and awaiting_tool_result:
        await agent._append_messages(tool_result)
        prompt = None
    elif _repeats_unanswered_message(agent.messages, prompt):
        # A transient model failure left this exact message unanswered; resume, don't duplicate.
        prompt = None
    first_new_message = len(agent.messages)
    retry_reason = _resume_retry_reason(agent, request)
    started_at = time.monotonic()
    cancel = threading.Event()
    deadline = (
        asyncio.get_running_loop().call_later(
            max(request.timeout_seconds - _DEADLINE_MARGIN_SECONDS, 1), cancel.set
        )
        if request.timeout_seconds
        else None
    )
    try:
        with collect_model_attempts(model_attempts, retry_reason):
            async for item in agent.stream_async(prompt, cancel_signal=cancel):
                event = item.get("event") if isinstance(item, dict) else None
                if not isinstance(event, dict):
                    continue
                usage = _usage_from_event(event, started_at, model_id)
                if usage is not None:
                    model_invocations.append(usage)
                delta = event.get("contentBlockDelta")
                if isinstance(delta, dict):
                    content_delta = delta.get("delta")
                    text = content_delta.get("text") if isinstance(content_delta, dict) else None
                    if isinstance(text, str):
                        text_output.append(text)
    except MaxTokensReachedException:
        logging.getLogger(__name__).warning(
            "Model output exhausted token limit: logicalTurnId=%s", request.logical_turn_id
        )
        return response_json(
            tool_calls=[],
            text_output="",
            model_invocations=model_invocations,
            model_attempts=model_attempts,
            stop_reason="max_tokens",
        )
    except Exception as error:
        if not _is_model_unavailable(error):
            raise
        logging.getLogger(__name__).warning(
            "Model unavailable: logicalTurnId=%s error=%r", request.logical_turn_id, error
        )
        await _record_unavailable_retry(agent, request, started_at)
        return _model_unavailable_response(model_invocations, model_attempts)
    finally:
        if deadline is not None:
            deadline.cancel()
    if cancel.is_set():
        logging.getLogger(__name__).warning(
            "Model call cancelled at deadline: logicalTurnId=%s timeoutSeconds=%s",
            request.logical_turn_id,
            request.timeout_seconds,
        )
        await _record_unavailable_retry(agent, request, started_at)
        return _model_unavailable_response(model_invocations, model_attempts)
    return response_json(
        tool_calls=_inline_function_calls(agent.messages[first_new_message:]),
        text_output="".join(text_output),
        model_invocations=model_invocations,
        model_attempts=model_attempts,
    )


def _model_unavailable_response(
    model_invocations: list[dict[str, Any]], model_attempts: list[dict[str, str]]
) -> str:
    return response_json(
        tool_calls=[],
        text_output="",
        model_invocations=model_invocations,
        model_attempts=model_attempts,
        stop_reason="model_unavailable",
    )


@app.entrypoint
async def invoke(payload: object, context: RequestContext) -> dict[str, Any]:
    request = parse_request(payload)
    session_id = context.session_id or request.actor_id
    result: dict[str, Any] = json.loads(await _run_turn(request, session_id))
    return result


if __name__ == "__main__":
    app.run()
