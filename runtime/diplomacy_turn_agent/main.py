"""Stateless AgentCore Runtime entrypoint for a single Diplomacy turn."""

import json
import os
import time
import uuid
from typing import Any

from bedrock_agentcore.runtime import BedrockAgentCoreApp
from model import load_model
from protocol import RuntimeRequest, parse_request, response_json
from strands import Agent, tool

app = BedrockAgentCoreApp()


def _system_prompt() -> str:
    return os.environ["DIPLOMACY_SYSTEM_PROMPT"]


def _tool_names() -> set[str]:
    return set(os.environ["DIPLOMACY_TOOL_NAMES"].split(","))


def _capture_tools(captured_calls: list[dict[str, Any]]) -> list[Any]:
    def capture(name: str, arguments: dict[str, Any]) -> str:
        captured_calls.append(
            {"id": f"captured-{len(captured_calls) + 1}", "name": name, "input": arguments}
        )
        return "Action captured for authoritative validation."

    @tool
    def submit_orders(orders: list[dict[str, Any]]) -> str:
        """Submit the power's orders for the current phase."""
        return capture("submit_orders", {"orders": orders})

    @tool
    def send_messages(messages: list[dict[str, str]]) -> str:
        """Send one or more private or public negotiation messages."""
        return capture("send_messages", {"messages": messages})

    @tool
    def end_negotiation() -> str:
        """Signal that negotiation is complete for this round."""
        return capture("end_negotiation", {})

    @tool
    def diary_entry(summary: str, plan: str) -> str:
        """Record a private diary entry and plan."""
        return capture("diary_entry", {"summary": summary, "plan": plan})

    @tool
    def narrate(
        overview: str,
        countries: list[dict[str, str]],
        opportunities: list[str],
        summary: str,
    ) -> str:
        """Write a season recap and updated running narrative."""
        return capture(
            "narrate",
            {
                "overview": overview,
                "countries": countries,
                "opportunities": opportunities,
                "summary": summary,
            },
        )

    all_tools = {
        "submit_orders": submit_orders,
        "send_messages": send_messages,
        "end_negotiation": end_negotiation,
        "diary_entry": diary_entry,
        "narrate": narrate,
    }
    return [candidate for name, candidate in all_tools.items() if name in _tool_names()]


def _usage_from_event(event: object, started_at: float) -> dict[str, Any] | None:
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
    metrics = metadata.get("metrics", {})
    latency_ms = metrics.get("latencyMs") if isinstance(metrics, dict) else None
    fields["latencyMs"] = (
        latency_ms
        if isinstance(latency_ms, int) and latency_ms >= 0
        else int((time.monotonic() - started_at) * 1000)
    )
    fields["invocationId"] = str(uuid.uuid4())
    fields["modelId"] = os.environ["DIPLOMACY_MODEL_ID"]
    return fields


async def _run_turn(request: RuntimeRequest) -> str:
    captured_calls: list[dict[str, Any]] = []
    text_output: list[str] = []
    model_invocations: list[dict[str, Any]] = []
    agent = Agent(
        model=load_model(),
        system_prompt=_system_prompt(),
        tools=_capture_tools(captured_calls),
    )
    started_at = time.monotonic()
    async for item in agent.stream_async(request.prompt):
        event = item.get("event") if isinstance(item, dict) else None
        if not isinstance(event, dict):
            continue
        usage = _usage_from_event(event, started_at)
        if usage is not None:
            model_invocations.append(usage)
        delta = event.get("contentBlockDelta")
        if isinstance(delta, dict):
            content_delta = delta.get("delta")
            text = content_delta.get("text") if isinstance(content_delta, dict) else None
            if isinstance(text, str):
                text_output.append(text)
    return response_json(
        tool_calls=captured_calls,
        text_output="".join(text_output),
        model_invocations=model_invocations,
    )


@app.entrypoint
async def invoke(payload: object, _context: object) -> dict[str, Any]:
    request = parse_request(payload)
    return json.loads(await _run_turn(request))


if __name__ == "__main__":
    app.run()
