"""Does `reasoningContent` ("thinking") appear on the initial tool_use-terminated call, the later
end_turn-terminated confirmation call, or both? Dumps raw stream events for both stages, for the
two models known to expose a structured `reasoningContent` block (ITALY/minimax, TURKEY/gpt-oss).

Usage: PYTHONPATH=lib python -m scripts.probe_thinking_timing
"""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

import boto3

os.environ.setdefault("GAMES_TABLE_NAME", "unused-probe-table")

from agents.harness_bridge.client import _agentcore_actor_id, _agentcore_session_id  # noqa: E402

# Dummy placeholders - fill in with real harness ARNs before running.
CASES = {
    "ITALY": (
        "arn:aws:bedrock-agentcore:eu-central-1:000000000000:harness/DiplomacyDevITALY-XXXXXXXXXX",
        "minimax.minimax-m2.5",
    ),
    "TURKEY": (
        "arn:aws:bedrock-agentcore:eu-central-1:000000000000:harness/DiplomacyDevTURKEY-XXXXXXXXXX",
        "openai.gpt-oss-120b",
    ),
}

NEGOTIATE_PROMPT = (
    "1901-SPRING-MOVEMENT Negotiation round 1. Negotiation is open - send at least one message "
    "to another power via the send_messages tool before ending your turn."
)

client = boto3.client("bedrock-agentcore", region_name="eu-central-1")
_catalog = {
    e["modelId"]: e
    for e in json.loads((Path(__file__).parent.parent / "lib/config/model-catalog.json").read_text())
}


def _bedrock_model_config(model_id: str) -> dict:
    entry = _catalog.get(model_id, {})
    config: dict = {"modelId": model_id}
    if entry.get("additionalParams"):
        config["additionalParams"] = entry["additionalParams"]
    if entry.get("apiFormat"):
        config["apiFormat"] = entry["apiFormat"]
    return config


def _has_reasoning(events: list[dict]) -> bool:
    return any("reasoningContent" in json.dumps(e) for e in events)


def probe(power: str, harness_arn: str, model_id: str) -> None:
    print(f"\n=== {power} ({model_id}) ===")
    game_id = f"probe-{uuid.uuid4()}"
    session_id = _agentcore_session_id(game_id, power)
    actor_id = _agentcore_actor_id(game_id, power)

    resp = client.invoke_harness(
        harnessArn=harness_arn,
        runtimeSessionId=session_id,
        actorId=actor_id,
        messages=[{"role": "user", "content": [{"text": NEGOTIATE_PROMPT}]}],
        model={"bedrockModelConfig": _bedrock_model_config(model_id)},
    )
    initial_events = list(resp["stream"])
    print(f"  initial (tool_use) call has reasoningContent: {_has_reasoning(initial_events)}")

    tool_use_blocks = []
    tool_result_blocks = []
    for event in initial_events:
        if "contentBlockStart" in event and "toolUse" in event["contentBlockStart"].get("start", {}):
            start = event["contentBlockStart"]["start"]["toolUse"]
            tool_use_blocks.append({"toolUse": {"toolUseId": start["toolUseId"], "name": start["name"], "input": {}}})
            tool_result_blocks.append(
                {
                    "toolResult": {
                        "toolUseId": start["toolUseId"],
                        "status": "success",
                        "content": [{"text": "Message sent."}],
                    }
                }
            )

    messages = [
        {"role": "assistant", "content": tool_use_blocks},
        {
            "role": "user",
            "content": tool_result_blocks
            + [{"text": "Acknowledged. Do not call any tool or function now - just reply with a short plain-text acknowledgment."}],
        },
    ]
    resp2 = client.invoke_harness(
        harnessArn=harness_arn,
        runtimeSessionId=session_id,
        actorId=actor_id,
        messages=messages,
        model={"bedrockModelConfig": _bedrock_model_config(model_id)},
    )
    confirmation_events = list(resp2["stream"])
    stop_reason = next(
        (e["messageStop"]["stopReason"] for e in confirmation_events if "messageStop" in e), None
    )
    print(f"  confirmation call stopReason: {stop_reason}")
    print(f"  confirmation call has reasoningContent: {_has_reasoning(confirmation_events)}")


if __name__ == "__main__":
    for power, (harness_arn, model_id) in CASES.items():
        probe(power, harness_arn, model_id)
