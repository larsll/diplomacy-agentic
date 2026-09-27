"""Functional check: does a real confirmation (toolResult) turn get real usage metadata back?

Unlike `test_send_confirmation_records_real_usage_from_end_turn_reply` (which mocks the
`invoke_harness` stream), this makes a real call through `_send_confirmation` against a
deployed Harness, using the exact toolUse/toolResult message shape production sends. Only
`write_frames`/DynamoDB are stubbed out (so no real game/table is touched) - the AgentCore
Harness invocation itself is real, which is what actually determines whether a `metadata`
usage event comes back for an `end_turn`-terminated confirmation reply.

Usage: PYTHONPATH=lib python -m scripts.probe_confirmation_usage \
    --harness-arn arn:aws:bedrock-agentcore:eu-central-1:000000000000:harness/DiplomacyDevGERMANY-XXXXXXXXXX \
    --model eu.amazon.nova-pro-v1:0
"""

from __future__ import annotations

import argparse
import os
import uuid
from typing import Any
from unittest.mock import patch

os.environ.setdefault("GAMES_TABLE_NAME", "unused-probe-table")

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--harness-arn", required=True)
parser.add_argument("--model", required=True)
args = parser.parse_args()

captured_frames: list[dict[str, Any]] = []


def _fake_write_frames(game_id: str, frames: list[dict[str, Any]]) -> None:
    captured_frames.extend(frames)


with patch("orchestration.frame_writer.write_frames", _fake_write_frames):
    from agents.harness_bridge.client import _invoke_once
    from agents.harness_bridge.messages import _send_confirmation

    game_id = f"probe-{uuid.uuid4()}"
    # The Harness rejects a toolResult-only turn as the first message in a session ("a
    # conversation must start with a user message"), same as production: a confirmation always
    # follows a real decision turn in the same session. Seed one here so the confirmation call
    # below is a faithful reproduction of the real message sequence.
    seed_tool_calls = _invoke_once(
        harness_arn=args.harness_arn,
        game_id=game_id,
        power="GERMANY",
        model_id=args.model,
        messages=[
            {
                "role": "user",
                "content": [{"text": "1901-SPRING-MOVEMENT. Submit your orders now."}],
            }
        ],
        phase="orders",
    )
    captured_frames.clear()  # only the confirmation call's usage frame is under test

    tool_calls = [{"id": c["id"], "name": c["name"], "input": c["input"]} for c in seed_tool_calls]
    tool_results = [
        {"toolUseId": c["id"], "status": "success", "content": [{"text": "Orders accepted."}]}
        for c in tool_calls
    ]
    _send_confirmation(
        harness_arn=args.harness_arn,
        game_id=game_id,
        power="GERMANY",
        model_id=args.model,
        tool_calls=tool_calls,
        tool_results=tool_results,
        phase="orders",
    )

print(f"Captured {len(captured_frames)} frame(s):")
for frame in captured_frames:
    print(frame)

assert len(captured_frames) == 1, "expected exactly one USAGE_REPORTED frame"
payload = captured_frames[0]["payload"]
assert payload["costComputed"] is True, f"expected costComputed=True, got {payload}"
assert payload.get("inputTokens", 0) > 0, f"expected real inputTokens, got {payload}"
print("\nPASS: confirmation call recorded real, nonzero usage.")
