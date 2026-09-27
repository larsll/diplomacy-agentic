"""Start a real, low-cost Diplomacy game execution against a deployed stage and report the result.

Usage: PYTHONPATH=lib python -m scripts.run_smoke_game --stage dev --max-game-turns 1

(`PYTHONPATH=lib` is needed because agents/api/config live under `lib/` — see pyproject.toml;
running without it fails with ``ModuleNotFoundError: No module named 'config'``.)

Bypasses the API (no Cognito token needed) by starting the Step Functions execution directly,
using the deployed default game config with negotiation shortened for speed and cost. This makes
real Bedrock/AgentCore calls and incurs real spend; keep --max-negotiation-rounds and
--max-messages-per-round low unless a fuller run is intended.
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import UTC, datetime
from typing import Any

import boto3

from config.game_config import merge_game_config

_TERMINAL_STATUSES = {"SUCCEEDED", "FAILED", "TIMED_OUT", "ABORTED"}


def _physical_resource_id(
    stack_name: str, logical_id_prefix: str, resource_type: str, region: str
) -> str:
    """Resolve a physical resource ID by logical-ID prefix, tolerant of CDK's hashed suffixes."""
    cloudformation = boto3.client("cloudformation", region_name=region)
    paginator = cloudformation.get_paginator("list_stack_resources")
    matches = [
        resource
        for page in paginator.paginate(StackName=stack_name)
        for resource in page["StackResourceSummaries"]
        if resource["ResourceType"] == resource_type
        and resource["LogicalResourceId"].startswith(logical_id_prefix)
    ]
    if len(matches) != 1:
        raise LookupError(
            f"Expected exactly one {resource_type} matching '{logical_id_prefix}*' in "
            f"{stack_name}, found {len(matches)}"
        )
    return str(matches[0]["PhysicalResourceId"])


def _resolve_config(
    max_negotiation_rounds: int, max_messages_per_round: int, max_game_turns: int
) -> dict[str, Any]:
    return merge_game_config(
        {
            "timing": {
                "maxNegotiationRounds": max_negotiation_rounds,
                "maxMessagesPerAgentPerRound": max_messages_per_round,
                "maxGameTurns": max_game_turns,
            }
        }
    )


def _wait_for_execution(
    client: Any, execution_arn: str, poll_interval: int, timeout: int
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while True:
        description = client.describe_execution(executionArn=execution_arn)
        status = description["status"]
        elapsed = int(time.monotonic() - (deadline - timeout))
        print(f"[{elapsed:>4}s] status={status}")
        if status in _TERMINAL_STATUSES:
            return dict(description)
        if time.monotonic() >= deadline:
            raise TimeoutError(
                f"Execution did not finish within {timeout}s (last status: {status})"
            )
        time.sleep(poll_interval)


def _frame_summary(frames_table_name: str, game_id: str) -> dict[str, Any]:
    table = boto3.resource("dynamodb").Table(frames_table_name)
    items: list[dict[str, Any]] = []
    query: dict[str, Any] = {
        "KeyConditionExpression": "PK = :pk",
        "ExpressionAttributeValues": {":pk": f"GAME#{game_id}"},
    }
    while True:
        response = table.query(**query)
        items.extend(response.get("Items", []))
        if "LastEvaluatedKey" not in response:
            break
        query["ExclusiveStartKey"] = response["LastEvaluatedKey"]

    counts_by_type: dict[str, int] = {}
    degraded_events: list[dict[str, Any]] = []
    for item in items:
        frame_type = item.get("type", "UNKNOWN")
        counts_by_type[frame_type] = counts_by_type.get(frame_type, 0) + 1
        if frame_type == "DEGRADED_EVENT":
            degraded_events.append(item.get("payload", {}))
    return {
        "totalFrames": len(items),
        "countsByType": counts_by_type,
        "degradedEvents": degraded_events,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--stage",
        default="dev",
        help="Deployed namespace to target, such as dev, demo, or a personal sandbox.",
    )
    parser.add_argument("--region", default="eu-central-1")
    parser.add_argument("--max-negotiation-rounds", type=int, default=1)
    parser.add_argument("--max-messages-per-round", type=int, default=8)
    parser.add_argument("--max-game-turns", type=int, default=1)
    parser.add_argument("--poll-interval", type=int, default=10)
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument("--game-id", default=None, help="Defaults to a timestamped smoke-test ID")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Resolve config and target ARNs, but do not start an execution",
    )
    args = parser.parse_args()

    game_id = args.game_id or f"smoke-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}"
    config = _resolve_config(
        args.max_negotiation_rounds, args.max_messages_per_round, args.max_game_turns
    )
    state_machine_arn = _physical_resource_id(
        f"AiDiplomacy-Orchestration-{args.stage}",
        "GameStateMachine",
        "AWS::StepFunctions::StateMachine",
        args.region,
    )
    frames_table_name = _physical_resource_id(
        f"AiDiplomacy-Data-{args.stage}", "Frames", "AWS::DynamoDB::Table", args.region
    )

    print(f"gameId: {game_id}")
    print(f"stateMachineArn: {state_machine_arn}")
    print(f"framesTable: {frames_table_name}")
    print(f"config: {json.dumps(config, sort_keys=True)}")
    if args.dry_run:
        return

    stepfunctions = boto3.client("stepfunctions", region_name=args.region)
    execution = stepfunctions.start_execution(
        stateMachineArn=state_machine_arn,
        name=game_id,
        input=json.dumps({"gameId": game_id, "config": config}),
    )
    print(f"executionArn: {execution['executionArn']}")

    description = _wait_for_execution(
        stepfunctions, execution["executionArn"], args.poll_interval, args.timeout
    )
    summary = _frame_summary(frames_table_name, game_id)
    print(json.dumps({"status": description["status"], **summary}, indent=2, sort_keys=True))
    if description["status"] != "SUCCEEDED":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
