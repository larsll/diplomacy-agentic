#!/usr/bin/env python3

import argparse
import json
import os
import uuid

import boto3

parser = argparse.ArgumentParser(description="Smoke test a Bedrock AgentCore Harness invocation.")
parser.add_argument(
    "--thinking", action="store_true", help="Enable Claude thinking request fields."
)
parser.add_argument("--model", default=os.environ.get("MODEL_ID"), help="Bedrock model ID to test.")
parser.add_argument(
    "--harness-arn", default=os.environ.get("HARNESS_ARN"), help="Harness ARN to invoke."
)
parser.add_argument(
    "--session-id",
    default=os.environ.get("BEDROCK_RUNTIME_SESSION_ID"),
    help="Runtime session ID to reuse.",
)
args = parser.parse_args()

HARNESS_ARN = args.harness_arn or os.environ.get(
    "HARNESS_ARN",
    # Dummy placeholder - fill in with a real harness ARN before running.
    "arn:aws:bedrock-agentcore:eu-central-1:000000000000:harness/DiplomacyDevFRANCE-XXXXXXXXXX",
)
SESSION_ID = args.session_id or os.environ.get("BEDROCK_RUNTIME_SESSION_ID") or str(uuid.uuid4())
MODEL_ID = args.model or os.environ.get("MODEL_ID", "global.anthropic.claude-sonnet-5")
ENABLE_THINKING = args.thinking or os.environ.get("ENABLE_THINKING", "false").lower() == "true"

client = boto3.client("bedrock-agentcore", region_name="eu-central-1")

invoke_kwargs = {
    "harnessArn": HARNESS_ARN,
    "runtimeSessionId": SESSION_ID,
    "messages": [
        {
            "role": "user",
            "content": [{"text": "Hello. Prepare for first round."}],
        }
    ],
}

if ENABLE_THINKING:
    api_format = None
    # "responses"-format models (Gemma, GPT-OSS, Nemotron, Mistral) take additionalParams fields
    # directly; converse-style models (Claude, GLM) nest them under additionalModelRequestFields.
    nest_under_additional_model_request_fields = True
    additional_params: dict[str, object] | None = None
    if MODEL_ID.startswith("global.anthropic.claude") or MODEL_ID.startswith("eu.anthropic.claude"):
        additional_params = {
            "thinking": {"type": "adaptive"},
            "output_config": {"effort": "low"},
        }
    elif (
        MODEL_ID.startswith("zai.glm")
        or MODEL_ID.startswith("minimax.minimax")
        or MODEL_ID.startswith("qwen.qwen3")
    ):
        # Z.AI's native chat-completions schema, not Claude's; see docs.z.ai/guides/llm/glm-4.6.
        additional_params = {"thinking": {"type": "enabled"}}
        api_format = "converse_stream"  # per lib/config/model-catalog.json's entry for this model
    elif MODEL_ID.startswith("google.gemma"):
        additional_params = {"reasoning": {"effort": "medium"}}
        api_format = "responses"  # per lib/config/model-catalog.json's entry for this model
        nest_under_additional_model_request_fields = False
    else:
        additional_params = None
        print(
            f"No known thinking configuration for model {MODEL_ID}; sending default request shape."
        )

    if additional_params:
        bedrock_model_config = {
            "modelId": MODEL_ID,
            "additionalParams": (
                {"additionalModelRequestFields": additional_params}
                if nest_under_additional_model_request_fields
                else additional_params
            ),
        }
        if api_format:
            bedrock_model_config["apiFormat"] = api_format
        invoke_kwargs["model"] = {"bedrockModelConfig": bedrock_model_config}


if MODEL_ID and "model" not in invoke_kwargs:
    invoke_kwargs["model"] = {"bedrockModelConfig": {"modelId": MODEL_ID}}

print(f"Using sessionId: {SESSION_ID}")
print(f"Using modelId: {MODEL_ID}")
print(f"Thinking enabled: {ENABLE_THINKING}")
response = client.invoke_harness(**invoke_kwargs)

for event in response.get("stream", []):
    if "metadata" in event:
        print("\nHarness stream metadata:")
        print(json.dumps(event["metadata"], indent=2, default=str))

    if "messageStop" in event:
        stop = event["messageStop"]
        if stop.get("stopReason"):
            print(f"\nStop reason: {stop['stopReason']}")

    if "contentBlockStart" in event:
        start = event["contentBlockStart"].get("start", {})
        if "toolUse" in start:
            print("\nTool call start:")
            print(json.dumps(start["toolUse"], indent=2, default=str))
        if "reasoningContent" in start:
            print("\nThinking/reasoning start:")
            print(json.dumps(start["reasoningContent"], indent=2, default=str))

    if "contentBlockDelta" in event:
        delta = event["contentBlockDelta"].get("delta", {})
        if "toolUse" in delta:
            print("\nTool call delta:")
            print(json.dumps(delta["toolUse"], indent=2, default=str))
        if "text" in delta:
            print(delta["text"], end="")
        if "reasoningContent" in delta:
            print("\nThinking/reasoning:")
            print(json.dumps(delta["reasoningContent"], indent=2, default=str))
        if "thinking" in delta:
            print("\nThinking:")
            print(json.dumps(delta["thinking"], indent=2, default=str))
print()
