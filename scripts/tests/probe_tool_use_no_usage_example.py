"""Minimal example: a tool_use-terminated Harness call returns no `metadata` (usage) event at
all - print every raw stream event to show it plainly.

Usage: PYTHONPATH=lib python -m scripts.probe_tool_use_no_usage_example
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import boto3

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


# Dummy placeholders - fill in with real harness ARNs before running.
HARNESSES = {
    "AUSTRIA": ("arn:aws:bedrock-agentcore:eu-central-1:000000000000:harness/DiplomacyDevAUSTRIA-XXXXXXXXXX", "zai.glm-4.7-flash"),
    "ENGLAND": ("arn:aws:bedrock-agentcore:eu-central-1:000000000000:harness/DiplomacyDevENGLAND-XXXXXXXXXX", "google.gemma-4-26b-a4b"),
    "FRANCE": ("arn:aws:bedrock-agentcore:eu-central-1:000000000000:harness/DiplomacyDevFRANCE-XXXXXXXXXX", "google.gemma-4-31b"),
    "GERMANY": ("arn:aws:bedrock-agentcore:eu-central-1:000000000000:harness/DiplomacyDevGERMANY-XXXXXXXXXX", "eu.amazon.nova-pro-v1:0"),
    "ITALY": ("arn:aws:bedrock-agentcore:eu-central-1:000000000000:harness/DiplomacyDevITALY-XXXXXXXXXX", "minimax.minimax-m2.5"),
    "RUSSIA": ("arn:aws:bedrock-agentcore:eu-central-1:000000000000:harness/DiplomacyDevRUSSIA-XXXXXXXXXX", "qwen.qwen3-32b"),
    "TURKEY": ("arn:aws:bedrock-agentcore:eu-central-1:000000000000:harness/DiplomacyDevTURKEY-XXXXXXXXXX", "openai.gpt-oss-120b"),
}

client = boto3.client("bedrock-agentcore", region_name="eu-central-1")


def probe(power: str, harness_arn: str, model_id: str) -> None:
    resp = client.invoke_harness(
        harnessArn=harness_arn,
        runtimeSessionId=str(uuid.uuid4()),
        actorId=power,
        messages=[
            {
                "role": "user",
                "content": [
                    {
                        "text": (
                            "1901-SPRING-MOVEMENT Negotiation round 1. Negotiation is open - "
                            "send at least one message to another power via the send_messages "
                            "tool before ending your turn."
                        )
                    }
                ],
            }
        ],
        model={"bedrockModelConfig": _bedrock_model_config(model_id)},
    )
    events = list(resp["stream"])
    text = "".join(e["contentBlockDelta"]["delta"].get("text", "") for e in events if "contentBlockDelta" in e)
    has_reasoning_block = any("reasoningContent" in e.get("contentBlockDelta", {}).get("delta", {}) for e in events)
    has_thinking_tag = "<thinking" in text
    stop_reason = next((e["messageStop"]["stopReason"] for e in events if "messageStop" in e), None)
    print(f"\n=== {power} ({model_id}) ===")
    print(f"  stopReason={stop_reason!r}  reasoningContent_block={has_reasoning_block}  <thinking>_tag_in_prose={has_thinking_tag}")
    if has_thinking_tag:
        snippet = text[: text.find("</thinking>") + len("</thinking>")] if "</thinking>" in text else text[:200]
        print(f"  prose excerpt: {snippet[:200]!r}")
    elif text.strip():
        print(f"  prose excerpt: {text.strip()[:200]!r}")


if __name__ == "__main__":
    for power, (harness_arn, model_id) in HARNESSES.items():
        probe(power, harness_arn, model_id)
