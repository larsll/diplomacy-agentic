from unittest.mock import Mock

import pytest

from agents.adapter_bedrock_runtime import invoke_agent as invoke_runtime_agent
from agents.adapter_types import AgentMalformedOutputError


def test_adapter_forces_tool_use_and_returns_only_tool_calls() -> None:
    client = Mock()
    client.converse.return_value = {
        "output": {
            "message": {
                "content": [{"toolUse": {"name": "submit_orders", "input": {"orders": []}}}]
            }
        },
        "usage": {"inputTokens": 12, "outputTokens": 4},
        "metrics": {"latencyMs": 35},
    }

    response = invoke_runtime_agent(
        power="FRANCE",
        model_id="example-model",
        provider="bedrock",
        system_prompt="system",
        user_content="user",
        tool_schema={
            "name": "submit_orders",
            "description": "Submit Diplomacy orders.",
            "inputSchema": {"type": "object"},
        },
        timeout_s=30,
        client=client,
    )

    assert response.tool_calls == [{"name": "submit_orders", "input": {"orders": []}}]
    assert response.raw_usage == {"input_tokens": 12, "output_tokens": 4}
    assert response.latency_ms == 35
    client.converse.assert_called_once()
    assert client.converse.call_args.kwargs["toolConfig"]["toolChoice"] == {
        "tool": {"name": "submit_orders"}
    }


def test_adapter_rejects_prose_without_a_forced_tool_call() -> None:
    client = Mock()
    client.converse.return_value = {
        "output": {"message": {"content": [{"text": "I will hold."}]}},
        "usage": {"inputTokens": 12, "outputTokens": 4},
        "metrics": {"latencyMs": 35},
    }

    with pytest.raises(AgentMalformedOutputError):
        invoke_runtime_agent(
            power="FRANCE",
            model_id="example-model",
            provider="bedrock",
            system_prompt="system",
            user_content="user",
            tool_schema={
                "name": "submit_orders",
                "description": "Submit Diplomacy orders.",
                "inputSchema": {"type": "object"},
            },
            timeout_s=30,
            client=client,
        )
