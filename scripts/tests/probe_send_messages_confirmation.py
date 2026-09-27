"""Exploratory probe: for each power, ask for a `send_messages` tool call (negotiation-style
turn), then send the toolResult confirmation (with the `end_turn`-nudge fix), and report
`outputTokens` for both calls.

Flow per power: **user message -> tool_call (send_messages) -> toolResult confirmation
(end_turn)**. No DynamoDB/frame writes - `write_frames` is stubbed to capture in-memory only.

Usage: PYTHONPATH=lib python -m scripts.probe_send_messages_confirmation
"""

from __future__ import annotations

import json
import uuid
from typing import Any
from unittest.mock import patch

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

NEGOTIATE_PROMPT = (
    "1901-SPRING-MOVEMENT Negotiation round 1. Negotiation is open - send at least one message "
    "to another power via the send_messages tool before ending your turn."
)


def probe(power: str) -> dict[str, Any]:
    import os

    os.environ.setdefault("GAMES_TABLE_NAME", "unused-probe-table")
    from agents.harness_bridge.client import _invoke_once
    from agents.harness_bridge.messages import _send_confirmation

    captured_frames: list[dict[str, Any]] = []

    def _fake_write_frames(_game_id: str, frames: list[dict[str, Any]]) -> None:
        captured_frames.extend(frames)

    game_id = f"probe-{uuid.uuid4()}"
    with patch("orchestration.frame_writer.write_frames", _fake_write_frames):
        tool_calls = _invoke_once(
            harness_arn=HARNESS_ARNS[power],
            game_id=game_id,
            power=power,
            model_id=MODEL_IDS[power],
            messages=[{"role": "user", "content": [{"text": NEGOTIATE_PROMPT}]}],
            phase="negotiate",
        )
        initial_usage = captured_frames[-1]["payload"] if captured_frames else None
        captured_frames.clear()

        tool_results = [
            {"toolUseId": call["id"], "status": "success", "content": [{"text": "Message sent."}]}
            for call in tool_calls
        ]
        _send_confirmation(
            harness_arn=HARNESS_ARNS[power],
            game_id=game_id,
            power=power,
            model_id=MODEL_IDS[power],
            tool_calls=tool_calls,
            tool_results=tool_results,
            phase="negotiate",
        )
        confirmation_usage = captured_frames[-1]["payload"] if captured_frames else None

    return {
        "power": power,
        "toolCalls": [call["name"] for call in tool_calls],
        "initialUsage": initial_usage,
        "confirmationUsage": confirmation_usage,
    }


if __name__ == "__main__":
    for power in HARNESS_ARNS:
        try:
            result = probe(power)
        except Exception as error:  # noqa: BLE001 - exploratory script, report and move on
            print(f"{power}: FAILED - {error!r}")
            continue
        print(f"\n=== {result['power']} ===")
        print(f"  tool calls made : {result['toolCalls']}")
        print(f"  initial call    : {json.dumps(result['initialUsage'])}")
        print(f"  confirmation    : {json.dumps(result['confirmationUsage'])}")
