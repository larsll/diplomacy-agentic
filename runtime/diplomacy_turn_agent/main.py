"""Session-backed AgentCore Runtime entrypoint for Diplomacy turns."""

import asyncio
import json
import logging
import os
import time
import uuid
from copy import deepcopy
from pathlib import Path
from typing import Any

import openai
from bedrock_agentcore.runtime import BedrockAgentCoreApp
from bedrock_agentcore.runtime.context import RequestContext
from botocore.exceptions import ClientError
from call_counter import ModelCallCounter, count_model_calls, observe_model
from credentials import ProviderAuthenticationError, ProviderConfigurationError, credentials
from memory.session import get_memory_session_manager
from model import (
    api_format,
    inject_rules,
    load_model,
    resolve_model_identity,
    system_prompt_content,
)
from protocol import RuntimeRequest, parse_request, response_json
from strands import Agent, tool
from strands.hooks import BeforeInvocationEvent
from strands.types.exceptions import (
    ConcurrencyException,
    MaxTokensReachedException,
    ModelThrottledException,
)
from year_window import DEFAULT_KEEP_YEARS, YearWindowConversationManager

from config.catalog import is_external_provider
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
# Bedrock reports these both as API errors and, mid-stream, as lower-camel EventStreamError codes.
_UNAVAILABLE_ERROR_CODES = {
    "serviceunavailableexception",
    "throttlingexception",
    "modelnotreadyexception",
    "internalserverexception",
}
_POLICY_VIOLATION_CODES = {"content_policy_violation"}
_POLICY_VIOLATION_PHRASE = "potentially violating our usage policy"
# Finish before the caller's own timeout so a stalled stream never outlives the request.
_DEADLINE_MARGIN_SECONDS = 5
# Once the model has finished its answer, only local bookkeeping (hooks, session persistence)
# remains, so the deadline moves to this margin before the caller's timeout.
_POST_MODEL_MARGIN_SECONDS = 1


def _is_model_unavailable(error: Exception) -> bool:
    if isinstance(error, ModelThrottledException):
        return True
    if isinstance(error, ClientError):
        code = str(error.response.get("Error", {}).get("Code", ""))
        return code.lower() in _UNAVAILABLE_ERROR_CODES
    return isinstance(
        error, openai.RateLimitError | openai.InternalServerError | openai.APIConnectionError
    )


def _is_policy_violation(error: BaseException) -> bool:
    """Whether OpenAI/Mantle rejected the request as violating its usage policy."""
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, openai.APIError) and (
            str(getattr(current, "code", None)).lower() in _POLICY_VIOLATION_CODES
            or _POLICY_VIOLATION_PHRASE in str(current).lower()
        ):
            return True
        current = current.__cause__
    return False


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


def _system_prompt(*, inject_rules: bool = True, additional_instructions: str | None = None) -> str:
    role = os.environ["DIPLOMACY_ROLE"]
    if role == "NARRATOR":
        return (_PROMPTS / "narrator_prompt.md").read_text(encoding="utf-8").strip()
    persona = (_PROMPTS / "persona_template.md").read_text(encoding="utf-8").strip()
    persona = persona.replace("{power}", role)
    if additional_instructions:
        # Appended after the neutral template, never replacing it (ADR 0002).
        persona = (
            f"{persona}\n\nAdditional instructions for {role}:\n{additional_instructions.strip()}"
        )
    map_block = f"Map adjacency:\n{render_static_map()}"
    if not inject_rules:
        return f"{persona}\n\n{map_block}"
    rules = (_PROMPTS / "rules_layer.md").read_text(encoding="utf-8").strip()
    return f"{rules}\n\n{persona}\n\n{map_block}"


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


def _tool_uses(messages: Any) -> list[dict[str, Any]]:
    """Every assistant toolUse block, whatever its name.

    A call to an unregistered tool must still reach the caller, which answers every call with a
    toolResult; leaving it unreported would leave its toolUse pending in the session.
    """
    if not isinstance(messages, list):
        return []
    return [
        tool_use
        for message in messages
        if message.get("role") == "assistant"
        for block in message.get("content", [])
        if isinstance(block, dict) and isinstance(tool_use := block.get("toolUse"), dict)
    ]


def _has_inline_function_call(messages: Any) -> bool:
    """Return True if messages contains an assistant toolUse."""
    return bool(_tool_uses(messages))


def _inline_function_calls(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "id": tool_use["toolUseId"],
            "name": tool_use["name"],
            "input": tool_use["input"],
        }
        for tool_use in _tool_uses(messages)
    ]


def _require_matching_results(
    agent_messages: Any, tool_result: dict[str, Any], description: str
) -> None:
    """Raise unless the result answers exactly the tool calls the last message left pending."""
    pending_ids = {tool_use["toolUseId"] for tool_use in _tool_uses(agent_messages[-1:])}
    result_ids = [block["toolResult"]["toolUseId"] for block in tool_result["content"]]
    if len(result_ids) != len(pending_ids) or set(result_ids) != pending_ids:
        raise ValueError(f"{description} toolResult IDs must match pending tool calls")


_MEMORY_WINDOW_KEY = "memory_window_years"
_CONTINUATION_KEY = "continuation_tool_result"
_RESET_KEY = "reset_history"


def _is_narrator() -> bool:
    """The narrator keeps no session: each narration is self-contained and replays its context."""
    return os.environ.get("DIPLOMACY_ROLE") == "NARRATOR"


def _apply_memory_window(event: BeforeInvocationEvent) -> None:
    """Adopt the request's retention window; runs only once the agent's busy guard is held.

    A request rejected as ``agent_busy`` never reaches this hook, so it cannot change the
    retention of the turn already running. An omitted window means the manager's default.
    """
    manager = event.agent.conversation_manager
    if isinstance(manager, YearWindowConversationManager):
        manager.keep_years = event.invocation_state.get(_MEMORY_WINDOW_KEY) or DEFAULT_KEEP_YEARS


async def _prepare_history(event: BeforeInvocationEvent) -> None:
    """Shape the history for this request; runs once the agent's busy guard is held.

    Doing this before the guard would let a rejected ``agent_busy`` request, or one whose IDs
    match no pending call, alter the history of the turn already running.
    """
    if event.invocation_state.get(_RESET_KEY):
        event.agent.messages.clear()
    continuation = event.invocation_state.get(_CONTINUATION_KEY)
    if continuation is None:
        return
    _require_matching_results(event.agent.messages, continuation, "Continuation")
    await event.agent._append_messages(continuation)


def agent_factory() -> Any:
    cache: dict[
        str, tuple[tuple[str, str], str | None, str | None, dict[str, Any] | None, Agent]
    ] = {}

    def get_or_create_agent(
        session_id: str,
        actor_id: str,
        model_id: str,
        provider: str | None = None,
        additional_instructions: str | None = None,
        reasoning_level: str | None = None,
        reasoning_params: dict[str, Any] | None = None,
    ) -> Agent:
        key = f"{session_id}/{actor_id}"
        identity = resolve_model_identity(model_id, provider)
        if key not in cache:
            agent = Agent(
                model=observe_model(
                    load_model(model_id, identity[0], reasoning_level, reasoning_params)
                    if reasoning_level is not None
                    else load_model(model_id, identity[0])
                ),
                session_manager=(
                    None if _is_narrator() else get_memory_session_manager(session_id, actor_id)
                ),
                conversation_manager=YearWindowConversationManager(),
                system_prompt=system_prompt_content(
                    _system_prompt(
                        inject_rules=inject_rules(model_id, identity[0]),
                        additional_instructions=additional_instructions,
                    ),
                    model_id,
                    identity[0],
                ),
                tools=_inline_tools(),
                checkpointing=True,
                hooks=[_apply_memory_window, _prepare_history],
            )
            cache[key] = (
                identity,
                additional_instructions,
                reasoning_level,
                deepcopy(reasoning_params),
                agent,
            )
        bound_identity, bound_instructions, bound_level, bound_params, agent = cache[key]
        if bound_identity != identity:
            raise ValueError(
                f"session {key} is bound to model {bound_identity[0]}/{bound_identity[1]}, "
                f"not {identity[0]}/{identity[1]}"
            )
        if bound_instructions != additional_instructions:
            raise ValueError(f"session {key} is bound to different additional instructions")
        if bound_level != reasoning_level or bound_params != reasoning_params:
            raise ValueError(f"session {key} is bound to different reasoning settings")
        return agent

    return get_or_create_agent


get_or_create_agent = agent_factory()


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


def _usage_from_event(
    event: object, started_at: float, model_id: str, provider: str | None = None
) -> dict[str, Any] | None:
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
    if api_format(model_id, provider) == "converse_stream":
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
    if provider is not None:
        fields["provider"] = provider
    return fields


async def _run_turn(request: RuntimeRequest, session_id: str) -> str:
    text_output: list[str] = []
    model_invocations: list[dict[str, Any]] = []
    model_id = request.model_id or os.environ["DIPLOMACY_MODEL_ID"]
    # A deployment-pinned model (narrator) may name its provider in the environment.
    requested_provider = request.provider or (
        None if request.model_id else os.environ.get("DIPLOMACY_MODEL_PROVIDER")
    )
    provider, _ = resolve_model_identity(model_id, requested_provider)
    if is_external_provider(provider):
        try:
            # Fail before touching the conversation when the credential is unusable.
            await asyncio.to_thread(credentials().api_key, provider)
        except ProviderConfigurationError as error:
            return _provider_failure_response("provider_not_configured", request, error)
    agent = get_or_create_agent(
        session_id,
        request.actor_id,
        model_id,
        provider,
        request.additional_instructions,
        request.reasoning_level,
        request.reasoning_params,
    )
    prompt: str | list[dict[str, Any]] | None = request.prompt
    tool_result = _tool_result_message(prompt)
    awaiting_tool_result = agent.messages and _has_inline_function_call([agent.messages[-1]])
    narrator = _is_narrator()
    if request.stage == "CONFIRMATION":
        if narrator:
            # No session records the exchange, so there is no pending call to settle.
            return response_json(tool_calls=[], text_output="", model_invocations=[])
        if tool_result is None:
            raise ValueError("Confirmation requires a toolResult message")
        if (
            agent.messages
            and agent.messages[-1].get("role") == tool_result["role"]
            and agent.messages[-1].get("content") == tool_result["content"]
        ):
            return response_json(tool_calls=[], text_output="", model_invocations=[])
        if not awaiting_tool_result:
            raise ValueError("Confirmation requires a pending tool call")
        _require_matching_results(agent.messages, tool_result, "Confirmation")
        await agent._append_messages(tool_result)
        return response_json(tool_calls=[], text_output="", model_invocations=[])
    invocation_state: dict[str, Any] = {_MEMORY_WINDOW_KEY: request.memory_window_years}
    if narrator:
        invocation_state[_RESET_KEY] = True
    elif tool_result is not None and awaiting_tool_result:
        # Appended by _prepare_history once the agent's busy guard is held.
        invocation_state[_CONTINUATION_KEY] = tool_result
        prompt = None
    elif _repeats_unanswered_message(agent.messages, prompt):
        # A transient model failure left this exact message unanswered; resume, don't duplicate.
        prompt = None
    # A narrator starts from an empty history, so only what follows its replayed prompt is new.
    first_new_message = (
        (len(prompt) if isinstance(prompt, list) else 1) if narrator else len(agent.messages)
    )
    started_at = time.monotonic()
    loop = asyncio.get_running_loop()
    origin = loop.time()
    soft_seconds = (
        max(request.timeout_seconds - _DEADLINE_MARGIN_SECONDS, 1)
        if request.timeout_seconds
        else None
    )
    hard_deadline = asyncio.timeout(soft_seconds)
    model_completed = False
    timed_out = False
    calls = ModelCallCounter()
    try:
        with count_model_calls(calls):
            # A hard cancel leaves only the unanswered prompt in the history, so a retry resumes it
            # instead of repeating it. Cancelling the consuming task also frees the Agent, which
            # releases its lock on exit.
            async with hard_deadline:
                async for item in agent.stream_async(prompt, invocation_state=invocation_state):
                    event = item.get("event") if isinstance(item, dict) else None
                    if not isinstance(event, dict):
                        continue
                    if "messageStop" in event and not model_completed:
                        model_completed = True
                        if request.timeout_seconds and soft_seconds is not None:
                            hard_deadline.reschedule(
                                origin
                                + max(
                                    request.timeout_seconds - _POST_MODEL_MARGIN_SECONDS,
                                    soft_seconds,
                                )
                            )
                    usage = _usage_from_event(event, started_at, model_id, provider)
                    if usage is not None:
                        model_invocations.append(usage)
                    delta = event.get("contentBlockDelta")
                    if isinstance(delta, dict):
                        content_delta = delta.get("delta")
                        text = (
                            content_delta.get("text") if isinstance(content_delta, dict) else None
                        )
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
            stop_reason="max_tokens",
            failed_model_calls=calls.failed(len(model_invocations)),
        )
    except TimeoutError:
        if not hard_deadline.expired():
            raise
        timed_out = True
    except ConcurrencyException:
        # An earlier call still holds this session's agent; nothing ran and nothing was throttled.
        logging.getLogger(__name__).warning(
            "Agent busy with an earlier request: logicalTurnId=%s", request.logical_turn_id
        )
        return response_json(
            tool_calls=[],
            text_output="",
            model_invocations=[],
            stop_reason="agent_busy",
            failed_model_calls=0,
        )
    except ProviderConfigurationError as error:
        return _provider_failure_response(
            "provider_not_configured", request, error, model_invocations, calls
        )
    except ProviderAuthenticationError as error:
        return _provider_failure_response(
            "provider_auth_failed", request, error, model_invocations, calls
        )
    except Exception as error:
        if _is_policy_violation(error):
            return _provider_failure_response(
                "provider_policy_violation", request, error, model_invocations, calls
            )
        if not _is_model_unavailable(error):
            raise
        logging.getLogger(__name__).warning(
            "Model unavailable: logicalTurnId=%s error=%s",
            request.logical_turn_id,
            credentials().redact(repr(error)),
        )
        return _model_unavailable_response(model_invocations, calls)
    tool_calls = _inline_function_calls(agent.messages[first_new_message:])
    if not tool_calls and agent.messages and agent.messages[-1].get("role") == "assistant":
        # The start index is stale if the history shrank during the turn; a trailing toolUse is new.
        tool_calls = _inline_function_calls(agent.messages[-1:])
        if tool_calls:
            logging.getLogger(__name__).warning(
                "Recovered tool calls from the trailing message: logicalTurnId=%s",
                request.logical_turn_id,
            )
    if timed_out:
        logging.getLogger(__name__).warning(
            "Deadline reached: logicalTurnId=%s timeoutSeconds=%s modelCompleted=%s",
            request.logical_turn_id,
            request.timeout_seconds,
            model_completed,
        )
        # A finished model call is kept; only its bookkeeping ran out of time.
        if not (model_completed and tool_calls):
            return _model_unavailable_response(
                model_invocations, calls, stop_reason="deadline_exceeded"
            )
    return response_json(
        tool_calls=tool_calls,
        text_output="".join(text_output),
        model_invocations=model_invocations,
        failed_model_calls=calls.failed(len(model_invocations)),
    )


def _provider_failure_response(
    stop_reason: str,
    request: RuntimeRequest,
    error: Exception,
    model_invocations: list[dict[str, Any]] | None = None,
    calls: ModelCallCounter | None = None,
) -> str:
    invocations = model_invocations or []
    # Credential errors carry fixed text; policy rejections carry the provider's own message, so
    # log only its sanitized, truncated form (never the prompt) to tell it from an infra failure.
    logging.getLogger(__name__).error(
        "Provider failure: logicalTurnId=%s reason=%s detail=%s",
        request.logical_turn_id,
        stop_reason,
        credentials().redact(str(error))[:300],
    )
    return response_json(
        tool_calls=[],
        text_output="",
        model_invocations=invocations,
        stop_reason=stop_reason,
        failed_model_calls=calls.failed(len(invocations)) if calls is not None else 0,
    )


def _model_unavailable_response(
    model_invocations: list[dict[str, Any]],
    calls: ModelCallCounter,
    stop_reason: str = "model_unavailable",
) -> str:
    return response_json(
        tool_calls=[],
        text_output="",
        model_invocations=model_invocations,
        stop_reason=stop_reason,
        failed_model_calls=calls.failed(len(model_invocations)),
    )


@app.entrypoint
async def invoke(payload: object, context: RequestContext) -> dict[str, Any]:
    request = parse_request(payload)
    session_id = context.session_id or request.actor_id
    result: dict[str, Any] = json.loads(await _run_turn(request, session_id))
    return result


if __name__ == "__main__":
    app.run()
