"""Start a real, low-cost Diplomacy game execution against a deployed stage and report the result.

Usage: PYTHONPATH=lib python -m scripts.run_smoke_game --stage dev --max-game-turns 1

(`PYTHONPATH=lib` is needed because agents/api/config live under `lib/` — see pyproject.toml;
running without it fails with ``ModuleNotFoundError: No module named 'config'``.)

Bypasses the HTTP API (no Cognito token needed) but starts the game the way `POST /games` does
(`api.create_game.start_game`: the game's META item, then the Step Functions execution), using the
stage's default game config from SSM with negotiation shortened for speed and cost. This makes
real Bedrock/AgentCore calls and incurs real spend; keep --max-negotiation-rounds and
--max-messages-per-round low unless a fuller run is intended.
"""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

import boto3

from api.create_game import start_game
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


def _stage_default_config(stage: str, region: str) -> dict[str, Any]:
    """The default game config deployed for the stage (the one `POST /games` merges onto)."""
    parameter = boto3.client("ssm", region_name=region).get_parameter(
        Name=f"/ai-diplomacy/{stage}/default-game-config"
    )
    config = json.loads(parameter["Parameter"]["Value"])
    if not isinstance(config, dict):
        raise ValueError(f"Default game config for stage {stage} is not a JSON object")
    return config


def _resolve_config(
    max_negotiation_rounds: int,
    max_messages_per_round: int,
    max_game_turns: int,
    defaults: Mapping[str, Any] | None = None,
    reasoning_levels: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Merge the shortened timing onto the stage defaults (the bundled ones when not given)."""
    return merge_game_config(
        {
            "timing": {
                "maxNegotiationRounds": max_negotiation_rounds,
                "maxMessagesPerAgentPerRound": max_messages_per_round,
                "maxGameTurns": max_game_turns,
            },
            **(
                {
                    "powers": {
                        power: {"reasoningLevel": level}
                        for power, level in reasoning_levels.items()
                    }
                }
                if reasoning_levels
                else {}
            ),
        },
        defaults=defaults,
    )


def _start_game(
    *,
    games_table_name: str,
    state_machine_arn: str,
    game_id: str,
    config: Mapping[str, Any],
    region: str,
) -> str:
    """Create the game and start its execution exactly as the API does; return the execution ARN."""
    start_game(
        games_table=boto3.resource("dynamodb", region_name=region).Table(games_table_name),
        stepfunctions=boto3.client("stepfunctions", region_name=region),
        state_machine_arn=state_machine_arn,
        game_id=game_id,
        resolved_config=config,
        created_by="run_smoke_game",
    )
    # Execution names are game ids, so the ARN follows from the state machine's.
    return f"{state_machine_arn.replace(':stateMachine:', ':execution:')}:{game_id}"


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


def _frame_summary(frames_table_name: str, game_id: str, region: str) -> dict[str, Any]:
    table = boto3.resource("dynamodb", region_name=region).Table(frames_table_name)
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
        help="Deployed namespace to target, such as dev, prod, or a personal sandbox.",
    )
    parser.add_argument("--region", default="eu-central-1")
    parser.add_argument("--max-negotiation-rounds", type=int, default=1)
    parser.add_argument("--max-messages-per-round", type=int, default=8)
    parser.add_argument("--max-game-turns", type=int, default=1)
    parser.add_argument("--poll-interval", type=int, default=10)
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument("--game-id", default=None, help="Defaults to a timestamped smoke-test ID")
    parser.add_argument(
        "--reasoning-level",
        action="append",
        default=[],
        metavar="POWER=LEVEL",
        help="Override the thinking level of a power (repeatable)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Resolve config and target ARNs, but do not start an execution",
    )
    args = parser.parse_args()

    reasoning_levels: dict[str, str] = {}
    for argument in args.reasoning_level:
        power, separator, level = argument.partition("=")
        if not separator or not power or not level or power in reasoning_levels:
            parser.error("--reasoning-level requires unique POWER=LEVEL values")
        reasoning_levels[power] = level
    game_id = args.game_id or f"smoke-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}"
    config = _resolve_config(
        args.max_negotiation_rounds,
        args.max_messages_per_round,
        args.max_game_turns,
        defaults=_stage_default_config(args.stage, args.region),
        reasoning_levels=reasoning_levels,
    )
    state_machine_arn = _physical_resource_id(
        f"AiDiplomacy-Orchestration-{args.stage}",
        "GameStateMachine",
        "AWS::StepFunctions::StateMachine",
        args.region,
    )
    games_table_name = _physical_resource_id(
        f"AiDiplomacy-Data-{args.stage}", "Games", "AWS::DynamoDB::Table", args.region
    )
    frames_table_name = _physical_resource_id(
        f"AiDiplomacy-Data-{args.stage}", "Frames", "AWS::DynamoDB::Table", args.region
    )

    print(f"gameId: {game_id}")
    print(f"stateMachineArn: {state_machine_arn}")
    print(f"gamesTable: {games_table_name}")
    print(f"framesTable: {frames_table_name}")
    print(f"config: {json.dumps(config, sort_keys=True)}")
    if args.dry_run:
        return

    execution_arn = _start_game(
        games_table_name=games_table_name,
        state_machine_arn=state_machine_arn,
        game_id=game_id,
        config=config,
        region=args.region,
    )
    print(f"executionArn: {execution_arn}")

    stepfunctions = boto3.client("stepfunctions", region_name=args.region)
    description = _wait_for_execution(
        stepfunctions, execution_arn, args.poll_interval, args.timeout
    )
    summary = _frame_summary(frames_table_name, game_id, args.region)
    print(json.dumps({"status": description["status"], **summary}, indent=2, sort_keys=True))
    if description["status"] != "SUCCEEDED":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
