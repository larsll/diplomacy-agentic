"""Exploratory probe: does `metadata` (usage)/`reasoningContent` (thinking) presence vary by
model/apiFormat, or is the tool_use-vs-end_turn split from `probe_confirmation_usage.py`
universal across every model this game uses?

Makes one real `invoke_harness` call per power (using each power's actual catalog model +
`additionalParams`/`apiFormat`, matching what production sends) with a plain prompt that does
NOT force tool use, so we can see the model's natural stop reason and every distinct event key
the stream returns. No DynamoDB/frame writes - this only prints raw stream events.

Usage: PYTHONPATH=lib python -m scripts.probe_all_harnesses_usage
"""

from __future__ import annotations

import json
from pathlib import Path

import boto3

_CATALOG_PATH = Path(__file__).parent.parent / "lib" / "config" / "model-catalog.json"

# Dummy placeholders - fill in with real harness ARNs before running.
HARNESS_ARNS = {
    "AUSTRIA": "arn:aws:bedrock-agentcore:eu-central-1:000000000000:harness/DiplomacyDevAUSTRIA-XXXXXXXXXX",
    "ENGLAND": "arn:aws:bedrock-agentcore:eu-central-1:000000000000:harness/DiplomacyDevENGLAND-XXXXXXXXXX",
    "FRANCE": "arn:aws:bedrock-agentcore:eu-central-1:000000000000:harness/DiplomacyDevFRANCE-XXXXXXXXXX",
    "GERMANY": "arn:aws:bedrock-agentcore:eu-central-1:000000000000:harness/DiplomacyDevGERMANY-XXXXXXXXXX",
    "ITALY": "arn:aws:bedrock-agentcore:eu-central-1:000000000000:harness/DiplomacyDevITALY-XXXXXXXXXX",
    "RUSSIA": "arn:aws:bedrock-agentcore:eu-central-1:000000000000:harness/DiplomacyDevRUSSIA-XXXXXXXXXX",
    "TURKEY": "arn:aws:bedrock-agentcore:eu-central-1:000000000000:harness/DiplomacyDevTURKEY-XXXXXXXXXX",
    "NARRATOR": "arn:aws:bedrock-agentcore:eu-central-1:000000000000:harness/DiplomacyDevNARRATOR-XXXXXXXXXX",
}
MODEL_IDS = {
    "AUSTRIA": "zai.glm-4.7-flash",
    "ENGLAND": "google.gemma-4-26b-a4b",
    "FRANCE": "google.gemma-4-31b",
    "GERMANY": "eu.amazon.nova-pro-v1:0",
    "ITALY": "minimax.minimax-m2.5",
    "RUSSIA": "qwen.qwen3-32b",
    "TURKEY": "openai.gpt-oss-120b",
    "NARRATOR": "openai.gpt-oss-120b",
}

client = boto3.client("bedrock-agentcore", region_name="eu-central-1")
catalog = {entry["modelId"]: entry for entry in json.loads(_CATALOG_PATH.read_text())}


def _bedrock_model_config(model_id: str) -> dict:
    entry = catalog.get(model_id, {})
    config: dict = {"modelId": model_id}
    if entry.get("additionalParams"):
        config["additionalParams"] = entry["additionalParams"]
    if entry.get("apiFormat"):
        config["apiFormat"] = entry["apiFormat"]
    return config


def probe(power: str) -> None:
    model_id = MODEL_IDS[power]
    print(f"\n=== {power} ({model_id}) ===")
    try:
        resp = client.invoke_harness(
            harnessArn=HARNESS_ARNS[power],
            runtimeSessionId=f"PROBE-{power}-EXPLORATORY-SESSION-000000000000",
            actorId=f"PROBE-{power}-EXPLORATORY-ACTOR-0000000000000",
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "text": (
                                "This is a one-off connectivity check, not a real game turn. "
                                "Reply with the single word OK in plain text and do not call "
                                "any tool or function."
                            )
                        }
                    ],
                }
            ],
            model={"bedrockModelConfig": _bedrock_model_config(model_id)},
        )
    except Exception as error:  # noqa: BLE001 - exploratory script, report and move on
        print(f"  INVOKE FAILED: {error!r}")
        return

    event_keys_seen: set[str] = set()
    stop_reason = None
    has_reasoning = False
    has_metadata = False
    usage = None
    for event in resp["stream"]:
        event_keys_seen.update(event.keys())
        if "messageStop" in event:
            stop_reason = event["messageStop"].get("stopReason")
        if "metadata" in event:
            has_metadata = True
            usage = event["metadata"].get("usage")
        if "contentBlockStart" in event:
            start = event["contentBlockStart"].get("start", {})
            if "reasoningContent" in start:
                has_reasoning = True
        if "contentBlockDelta" in event:
            delta = event["contentBlockDelta"].get("delta", {})
            if "reasoningContent" in delta:
                has_reasoning = True

    print(f"  event keys seen : {sorted(event_keys_seen)}")
    print(f"  stopReason      : {stop_reason}")
    print(f"  reasoning block : {has_reasoning}")
    print(f"  metadata present: {has_metadata}  usage: {json.dumps(usage)}")


if __name__ == "__main__":
    for power in HARNESS_ARNS:
        probe(power)
