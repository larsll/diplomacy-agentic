"""Ad hoc experiment: does extended thinking + toolChoice="auto" produce a usable tool call?

Not part of the production adapter path (agents/_converse.py still forces toolChoice). Run this
manually with credentials that have bedrock:InvokeModel/Converse (the agentic sandbox role only
has bedrock-agentcore:* on our own Harnesses, not raw model invocation):

    python -m scripts.try_thinking_auto_tools

Prints the full Converse response so you can inspect the reasoningContent block(s) alongside any
toolUse block, and whether Sonnet 5 reliably calls the tool without toolChoice forcing it to.
"""

from __future__ import annotations

import argparse
import json

import boto3

_SUBMIT_ORDERS_TOOL = {
    "toolSpec": {
        "name": "submit_orders",
        "description": "Submit the power's orders for the current phase.",
        "inputSchema": {
            "json": {
                "type": "object",
                "required": ["orders"],
                "properties": {
                    "orders": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["type", "location"],
                            "properties": {
                                "type": {
                                    "type": "string",
                                    "enum": [
                                        "HOLD",
                                        "MOVE",
                                        "CONVOY_MOVE",
                                        "SUPPORT",
                                        "CONVOY_TRANSPORT",
                                        "RETREAT",
                                        "DISBAND",
                                        "BUILD",
                                    ],
                                },
                                "location": {"type": "string"},
                                "destination": {"type": "string"},
                                "source": {"type": "string"},
                                "unitType": {"type": "string", "enum": ["ARMY", "FLEET"]},
                            },
                        },
                    }
                },
            }
        },
    }
}

_SYSTEM_PROMPT = (
    "You are playing FRANCE in a game of Diplomacy. It is Spring 1901. You hold Paris, "
    "Marseilles, and Brest, each with one army. Decide your orders for this phase and submit "
    "them with the submit_orders tool."
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-id", default="eu.anthropic.claude-sonnet-5")
    parser.add_argument("--region", default="eu-central-1")
    parser.add_argument("--effort", default="low", choices=["low", "medium", "high"])
    parser.add_argument("--max-tokens", type=int, default=4096)
    args = parser.parse_args()

    client = boto3.client("bedrock-runtime", region_name=args.region)
    response = client.converse(
        modelId=args.model_id,
        system=[{"text": _SYSTEM_PROMPT}],
        messages=[{"role": "user", "content": [{"text": "Submit your orders for Spring 1901."}]}],
        toolConfig={"tools": [_SUBMIT_ORDERS_TOOL], "toolChoice": {"auto": {}}},
        inferenceConfig={"maxTokens": args.max_tokens},
        additionalModelRequestFields={
            "thinking": {"type": "adaptive"},
            "output_config": {"effort": args.effort},
        },
    )

    print(json.dumps(response["output"]["message"], indent=2, default=str))
    print("---")
    print(json.dumps({"usage": response["usage"], "metrics": response["metrics"]}, indent=2))

    content_types = [next(iter(block)) for block in response["output"]["message"]["content"]]
    print(f"\nContent block types in order: {content_types}")
    if "toolUse" not in content_types:
        print("No toolUse block — auto toolChoice did not call the tool this time.")


if __name__ == "__main__":
    main()
