"""Lambda entry point that routes game requests to a provider adapter."""

from dataclasses import asdict
from typing import Any

from agents.adapter_bedrock_runtime import invoke_agent as invoke_runtime_agent


def lambda_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """Invoke the configured provider and return its structured tool calls."""
    if event["provider"] != "bedrock":
        raise ValueError(f"Unsupported provider: {event['provider']}")
    response = invoke_runtime_agent(
        power=event["power"],
        model_id=event["modelId"],
        provider=event["provider"],
        system_prompt=event["systemPrompt"],
        user_content=event["userContent"],
        tool_schema=event["toolSchema"],
        timeout_s=event["timeoutSeconds"],
    )
    return asdict(response)
