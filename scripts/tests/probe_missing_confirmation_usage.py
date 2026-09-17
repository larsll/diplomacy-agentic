"""Diagnose ENGLAND (gemma-4-26b-a4b) and ITALY (minimax-m2.5): their confirmation-turn replies
hit the expected "no tool use" path, but still returned no `metadata` usage event - unlike the
other 5 powers. This bypasses `_invoke_once`/`_send_confirmation` and calls `invoke_harness`
directly so we can see the exact raw stream (stop reason, event keys, timing) for that call.

Usage: PYTHONPATH=lib python -m scripts.probe_missing_confirmation_usage
"""

from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path

import boto3

os.environ.setdefault("GAMES_TABLE_NAME", "unused-probe-table")

from agents.harness_bridge.client import _agentcore_actor_id, _agentcore_session_id, _invoke_once  # noqa: E402

# Dummy placeholders - fill in with real harness ARNs before running.
CASES = {
    "ENGLAND": (
        "arn:aws:bedrock-agentcore:eu-central-1:000000000000:harness/DiplomacyDevENGLAND-XXXXXXXXXX",
        "google.gemma-4-26b-a4b",
    ),
    "ITALY": (
        "arn:aws:bedrock-agentcore:eu-central-1:000000000000:harness/DiplomacyDevITALY-XXXXXXXXXX",
        "minimax.minimax-m2.5",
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


def probe(power: str, harness_arn: str, model_id: str) -> None:
    print(f"\n=== {power} ({model_id}) ===")
    game_id = f"probe-{uuid.uuid4()}"

    # Seed the session with a real send_messages tool call, same as production.
    seed_tool_calls = _invoke_once(
        harness_arn=harness_arn,
        game_id=game_id,
        power=power,
        model_id=model_id,
        messages=[{"role": "user", "content": [{"text": NEGOTIATE_PROMPT}]}],
        phase="negotiate",
    )
    print(f"  seed tool calls: {[c['name'] for c in seed_tool_calls]}")

    session_id = _agentcore_session_id(game_id, power)
    actor_id = _agentcore_actor_id(game_id, power)
    tool_use_blocks = [
        {"toolUse": {"toolUseId": c["id"], "name": c["name"], "input": c["input"]}}
        for c in seed_tool_calls
    ]
    tool_result_blocks = [
        {
            "toolResult": {
                "toolUseId": c["id"],
                "status": "success",
                "content": [{"text": "Message sent."}],
            }
        }
        for c in seed_tool_calls
    ]
    messages = [
        {"role": "assistant", "content": tool_use_blocks},
        {
            "role": "user",
            "content": tool_result_blocks
            + [
                {
                    "text": (
                        "Acknowledged. Do not call any tool or function now - just reply with "
                        "a short plain-text acknowledgment."
                    )
                }
            ],
        },
    ]

    start = time.monotonic()
    resp = client.invoke_harness(
        harnessArn=harness_arn,
        runtimeSessionId=session_id,
        actorId=actor_id,
        messages=messages,
        model={"bedrockModelConfig": _bedrock_model_config(model_id)},
    )
    events = list(resp["stream"])
    elapsed_ms = (time.monotonic() - start) * 1000
    print(f"  wall-clock time for confirmation call: {elapsed_ms:.0f}ms")
    for event in events:
        print(" ", json.dumps(event, default=str)[:300])


if __name__ == "__main__":
    for power, (harness_arn, model_id) in CASES.items():
        probe(power, harness_arn, model_id)
