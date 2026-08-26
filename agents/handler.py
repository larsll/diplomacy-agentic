"""Lambda entry point that routes game requests to a provider adapter."""

from dataclasses import asdict
from typing import Any

from agents.adapter_bedrock_runtime import invoke_agent as invoke_runtime_agent
from agents.prompt_assembly import assemble_prompt, load_action_schema


def lambda_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """Invoke the configured provider and return its structured tool calls."""
    if event["provider"] != "bedrock":
        raise ValueError(f"Unsupported provider: {event['provider']}")
    prompt = assemble_prompt(
        power=event["power"],
        game_state=event["gameState"],
        inbox=event.get("inbox", []),
        public_press=event.get("publicPress", []),
        prompt_override=event.get("promptOverride"),
    )
    response = invoke_runtime_agent(
        power=event["power"],
        model_id=event["modelId"],
        provider=event["provider"],
        system_prompt=prompt.system_prompt,
        user_content=prompt.user_content,
        tool_schema=load_action_schema(event["action"]),
        timeout_s=event["timeoutSeconds"],
    )
    return asdict(response)
