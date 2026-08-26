"""Shared Bedrock Converse implementation for forced tool use."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import ReadTimeoutError

from agents.adapter_types import AgentMalformedOutputError, AgentResponse, AgentTimeoutError


def invoke_converse_agent(
    *,
    service_name: str,
    power: str,
    model_id: str,
    provider: str,
    system_prompt: str,
    user_content: str,
    tool_schema: Mapping[str, Any],
    timeout_s: int,
    client: Any | None = None,
) -> AgentResponse:
    """Invoke a Converse-compatible provider and extract forced tool calls only."""
    del power, provider
    converse_client = client or boto3.client(
        service_name,
        config=Config(connect_timeout=timeout_s, read_timeout=timeout_s),
    )
    try:
        response = converse_client.converse(
            modelId=model_id,
            system=[{"text": system_prompt}],
            messages=[{"role": "user", "content": [{"text": user_content}]}],
            toolConfig={
                "tools": [
                    {
                        "toolSpec": {
                            "name": tool_schema["name"],
                            "description": tool_schema["description"],
                            "inputSchema": {"json": tool_schema["inputSchema"]},
                        }
                    }
                ],
                "toolChoice": {"tool": {"name": tool_schema["name"]}},
            },
        )
    except ReadTimeoutError as error:
        raise AgentTimeoutError("Model invocation timed out") from error

    tool_calls = [
        {"name": content["toolUse"]["name"], "input": content["toolUse"]["input"]}
        for content in response["output"]["message"]["content"]
        if "toolUse" in content
    ]
    if not tool_calls:
        raise AgentMalformedOutputError("Model response did not include a forced tool call")

    usage = response["usage"]
    return AgentResponse(
        tool_calls=tool_calls,
        raw_usage={"input_tokens": usage["inputTokens"], "output_tokens": usage["outputTokens"]},
        latency_ms=response["metrics"]["latencyMs"],
    )
