"""Call the underlying `bedrock-runtime` Converse API directly (bypassing the AgentCore
Harness entirely) with a plain system prompt and a question designed to elicit visible
reasoning, to see if the harness is adding/stripping anything around `<thinking>` tags or
`reasoningContent` blocks.

Usage: PYTHONPATH=lib python -m scripts.probe_direct_runtime_thinking
"""

from __future__ import annotations

import json

import boto3

SYSTEM_PROMPT = [{"text": "You are a careful strategic reasoner. Think step by step before answering."}]
QUESTION = (
    "A train leaves city A at 60mph heading to city B, 300 miles away. Another train leaves "
    "city B at the same time heading to city A at 40mph. How long until they meet, and how far "
    "from city A? Show your reasoning."
)

MODELS = {
    "nova-pro (no thinking config)": ("eu.amazon.nova-pro-v1:0", None),
    "nova-pro (reasoning_config attempt)": (
        "eu.amazon.nova-pro-v1:0",
        {"reasoning_config": {"type": "enabled"}},
    ),
    "claude-sonnet-5 (adaptive thinking, per catalog)": (
        "eu.anthropic.claude-sonnet-5",
        {"thinking": {"type": "adaptive"}, "output_config": {"effort": "medium"}},
    ),
    "glm-4.7-flash (thinking enabled, per catalog)": (
        "zai.glm-4.7-flash",
        {"thinking": {"type": "enabled"}},
    ),
    "glm-4.7-flash (no thinking config)": ("zai.glm-4.7-flash", None),
    "minimax-m2.5 (thinking enabled, per catalog)": (
        "minimax.minimax-m2.5",
        {"thinking": {"type": "enabled"}},
    ),
    "minimax-m2.5 (no thinking config)": ("minimax.minimax-m2.5", None),
    "qwen3-32b (no thinking config, no apiFormat in catalog)": ("qwen.qwen3-32b", None),
    "gemma-4-26b-a4b (reasoning effort, per catalog)": (
        "google.gemma-4-26b-a4b",
        {"reasoning": {"effort": "medium"}},
    ),
    "gemma-4-26b-a4b (no reasoning config)": ("google.gemma-4-26b-a4b", None),
    "gpt-oss-120b (reasoning effort, per catalog)": (
        "openai.gpt-oss-120b",
        {"reasoning": {"effort": "medium"}},
    ),
    "gpt-oss-120b (no reasoning config)": ("openai.gpt-oss-120b", None),
}

client = boto3.client("bedrock-runtime", region_name="eu-central-1")

for label, (model_id, additional_fields) in MODELS.items():
    print(f"\n=== {label}: {model_id} ===")
    kwargs = {
        "modelId": model_id,
        "system": SYSTEM_PROMPT,
        "messages": [{"role": "user", "content": [{"text": QUESTION}]}],
    }
    if additional_fields:
        kwargs["additionalModelRequestFields"] = additional_fields
    try:
        resp = client.converse_stream(**kwargs)
        has_reasoning_block = False
        has_thinking_tag = False
        stop_reason = None
        text = ""
        for event in resp["stream"]:
            delta = event.get("contentBlockDelta", {}).get("delta", {})
            if "reasoningContent" in delta:
                has_reasoning_block = True
            if "text" in delta:
                text += delta["text"]
            if "messageStop" in event:
                stop_reason = event["messageStop"]["stopReason"]
        has_thinking_tag = "<thinking" in text
        print(f"  stopReason={stop_reason} reasoningContent={has_reasoning_block} <thinking>_tag={has_thinking_tag}")
    except Exception as error:  # noqa: BLE001 - exploratory script, report and move on
        print(f"  FAILED: {error!r}")
