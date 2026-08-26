"""Adapter for the standard Amazon Bedrock Converse endpoint."""

from typing import Any

from agents._converse import invoke_converse_agent
from agents.adapter_types import AgentResponse


def invoke_agent(
    power: str,
    model_id: str,
    provider: str,
    system_prompt: str,
    user_content: str,
    tool_schema: dict[str, Any],
    timeout_s: int,
    client: Any | None = None,
) -> AgentResponse:
    """Invoke a standard Bedrock model through forced Converse tool use."""
    return invoke_converse_agent(
        service_name="bedrock-runtime",
        power=power,
        model_id=model_id,
        provider=provider,
        system_prompt=system_prompt,
        user_content=user_content,
        tool_schema=tool_schema,
        timeout_s=timeout_s,
        client=client,
    )
