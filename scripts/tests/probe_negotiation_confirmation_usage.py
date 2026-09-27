"""Exploratory probe: for each power, force a real `send_messages` tool call (negotiation
phase), then send the same confirmation reply production sends afterward, and report the
confirmation call's real token usage (in particular `outputTokens`) per model.

Validates that the "nudge toward end_turn" fix (`_tool_result_message`) reliably produces a
short, cheap, `end_turn`-terminated confirmation reply - and lets us see whether outputTokens on
that confirmation call varies meaningfully across models - not just for GERMANY/orders as
already checked in `probe_confirmation_usage.py`, but across every negotiation-capable power.

Usage: PYTHONPATH=lib python -m scripts.probe_negotiation_confirmation_usage
"""

from __future__ import annotations

import json
import os
import uuid
from unittest.mock import Mock, patch

os.environ.setdefault("GAMES_TABLE_NAME", "unused-probe-table")

from agents.harness_bridge.client import _invoke_once
from agents.harness_bridge.messages import _send_confirmation

# Dummy placeholders - fill in with real harness ARNs before running.
HARNESS_ARNS = {
    "AUSTRIA": "arn:aws:bedrock-agentcore:eu-central-1:000000000000:harness/DiplomacyDevAUSTRIA-XXXXXXXXXX",
    "ENGLAND": "arn:aws:bedrock-agentcore:eu-central-1:000000000000:harness/DiplomacyDevENGLAND-XXXXXXXXXX",
    "FRANCE": "arn:aws:bedrock-agentcore:eu-central-1:000000000000:harness/DiplomacyDevFRANCE-XXXXXXXXXX",
    "GERMANY": "arn:aws:bedrock-agentcore:eu-central-1:000000000000:harness/DiplomacyDevGERMANY-XXXXXXXXXX",
    "ITALY": "arn:aws:bedrock-agentcore:eu-central-1:000000000000:harness/DiplomacyDevITALY-XXXXXXXXXX",
    "RUSSIA": "arn:aws:bedrock-agentcore:eu-central-1:000000000000:harness/DiplomacyDevRUSSIA-XXXXXXXXXX",
    "TURKEY": "arn:aws:bedrock-agentcore:eu-central-1:000000000000:harness/DiplomacyDevTURKEY-XXXXXXXXXX",
}
MODEL_IDS = {
    "AUSTRIA": "zai.glm-4.7-flash",
    "ENGLAND": "google.gemma-4-26b-a4b",
    "FRANCE": "google.gemma-4-31b",
    "GERMANY": "eu.amazon.nova-pro-v1:0",
    "ITALY": "minimax.minimax-m2.5",
    "RUSSIA": "qwen.qwen3-32b",
    "TURKEY": "openai.gpt-oss-120b",
}

NEGOTIATION_PROMPT = (
    "1901-SPRING-MOVEMENT Negotiation round 1. Send at least one message to another power "
    "proposing a non-aggression arrangement, using the send_messages tool."
)

captured: dict[str, list[dict]] = {}


def _fake_write_frames(game_id: str, frames: list[dict]) -> None:
    captured.setdefault(game_id, []).extend(frames)


def probe(power: str) -> None:
    model_id = MODEL_IDS[power]
    harness_arn = HARNESS_ARNS[power]
    game_id = f"probe-negconf-{uuid.uuid4()}"
    print(f"\n=== {power} ({model_id}) ===")

    with (
        patch("orchestration.frame_writer.write_frames", _fake_write_frames),
        patch("boto3.resource", Mock()),
    ):
        try:
            tool_calls = _invoke_once(
                harness_arn=harness_arn,
                game_id=game_id,
                power=power,
                model_id=model_id,
                messages=[{"role": "user", "content": [{"text": NEGOTIATION_PROMPT}]}],
                phase="negotiate",
            )
        except Exception as error:  # noqa: BLE001 - exploratory, report and move on
            print(f"  initial tool-use call FAILED: {error!r}")
            return

        print(f"  initial call tool_calls: {[c['name'] for c in tool_calls]}")

        tool_results = [
            {"toolUseId": c["id"], "status": "success", "content": [{"text": "Message sent."}]}
            for c in tool_calls
        ]
        _send_confirmation(
            harness_arn=harness_arn,
            game_id=game_id,
            power=power,
            model_id=model_id,
            tool_calls=tool_calls,
            tool_results=tool_results,
            phase="negotiate",
        )

    frames = captured.get(game_id, [])
    usage_frames = [f for f in frames if f["type"] == "USAGE_REPORTED"]
    if not usage_frames:
        print("  NO USAGE FRAME captured for confirmation call")
        return
    initial_payload = usage_frames[0]["payload"]
    print(
        f"  INITIAL (tool_use) call usage: costComputed={initial_payload['costComputed']} "
        f"inputTokens={initial_payload.get('inputTokens')} "
        f"outputTokens={initial_payload.get('outputTokens')} "
        f"assumptions={initial_payload.get('assumptions')}"
    )
    if len(usage_frames) < 2:
        print("  NO USAGE FRAME captured for confirmation call")
        return
    payload = usage_frames[-1]["payload"]
    print(
        f"  CONFIRMATION call usage : inputTokens={payload.get('inputTokens')} "
        f"outputTokens={payload.get('outputTokens')} costComputed={payload['costComputed']} "
        f"costUsd={payload['costUsd']} latencyMs={payload.get('latencyMs')}"
    )


if __name__ == "__main__":
    for power in HARNESS_ARNS:
        probe(power)
