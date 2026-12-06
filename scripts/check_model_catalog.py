"""Check that every model-catalog entry works against the deployed AgentCore Runtime.

Usage: PYTHONPATH=lib python -m scripts.check_model_catalog --stage dev [--models SELECTOR ...]

A SELECTOR is `provider/modelId` (for example `ollama-cloud/gpt-oss:120b`) or a bare modelId, which
selects every provider's entry with that ID. External providers must be enabled for the stage
(`externalProviders` CDK context) with a provisioned key before their entries can pass.

Each model gets its own throwaway Runtime session on one national Runtime, with the model
selected per request (as a real game does). Each check makes two real model calls:
1. a prompt requiring an `end_negotiation` tool call;
2. a toolResult continuation in the same session, which must return another tool call. With the
   same system prompt prefix, this call is where prompt-cache reads should show up.

Spend is real but small. No game, frames, or spend records are written, but each check leaves
AgentCore Memory events for its throwaway actor (these expire with the memory's event expiry).
The Runtime offers tools in auto mode; these checks do not force the provider's tool-choice API.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import boto3
from botocore.exceptions import ClientError

from agents.adapter_types import (
    AgentMalformedOutputError,
    AgentTimeoutError,
    BedrockThrottlingError,
)
from agents.runtime_bridge.client import (
    RuntimeInvocation,
    _runtime_session_id,
    invoke_runtime_once,
)
from config.catalog import effective_params, entry_key, load_catalog, provider_registry

_PROMPT = (
    "This is an infrastructure configuration check, not a game turn. "
    "Call the end_negotiation tool now. Do not send messages or write any other text."
)
_CONTINUATION = "Configuration check: call the end_negotiation tool exactly once more."


@dataclass
class ModelCheck:
    model_id: str
    provider: str
    api_format: str
    reasoning_level: str | None = None
    ok: bool = False
    error: str | None = None
    calls: list[dict[str, int]] = field(default_factory=list)


def _runtime_arn(stage: str, power: str, region: str) -> str:
    stack = boto3.client("cloudformation", region_name=region).describe_stacks(
        StackName=f"AiDiplomacy-Agent-{stage}"
    )["Stacks"][0]
    matches = [
        output["OutputValue"]
        for output in stack.get("Outputs", [])
        if f"{power}RuntimeAgentRuntimeArn" in output["OutputKey"]
    ]
    if len(matches) != 1:
        raise LookupError(f"Expected one {power} Runtime ARN output, found {len(matches)}")
    return str(matches[0])


def _usage(model_id: str, provider: str, result: RuntimeInvocation) -> dict[str, int]:
    foreign = {(item.provider or provider, item.model_id) for item in result.model_invocations} - {
        (provider, model_id)
    }
    if foreign:
        raise ValueError(f"Runtime reported usage for other model(s): {sorted(foreign)}")
    if not result.model_invocations:
        raise ValueError("Runtime reported no model invocation usage")
    return {
        "inputTokens": sum(item.input_tokens for item in result.model_invocations),
        "outputTokens": sum(item.output_tokens for item in result.model_invocations),
        "cacheReadInputTokens": sum(
            item.cache_read_input_tokens for item in result.model_invocations
        ),
        "cacheWriteInputTokens": sum(
            item.cache_write_input_tokens for item in result.model_invocations
        ),
        "latencyMs": sum(item.latency_ms for item in result.model_invocations),
    }


def _require_tool_call(result: RuntimeInvocation, attempt: str) -> None:
    if result.stop_reason in (
        "provider_not_configured",
        "provider_auth_failed",
        "provider_policy_violation",
    ):
        raise ValueError(f"{attempt}: {result.stop_reason}")
    if result.stop_reason == "max_tokens":
        raise ValueError(f"{attempt}: output token limit reached before a tool call")
    if not any(call["name"] == "end_negotiation" for call in result.tool_calls):
        raise ValueError(
            f"{attempt}: no tool call for end_negotiation; text was {result.text_output[:200]!r}"
        )


def _runtime_error_detail(
    runtime_arn: str, session_id: str, region: str, started_ms: int
) -> str | None:
    """Pull the Runtime container's own error for a session (InvokeAgentRuntime only says 500)."""
    runtime_id = runtime_arn.rsplit("/", 1)[-1]
    logs = boto3.client("logs", region_name=region)
    for _ in range(4):
        try:
            events = logs.filter_log_events(
                logGroupName=f"/aws/bedrock-agentcore/runtimes/{runtime_id}-DEFAULT",
                startTime=started_ms,
                filterPattern=f'"Invocation failed" "{session_id}"',
            )["events"]
        except ClientError:
            return None
        for event in reversed(events):
            try:
                record = json.loads(event["message"])
            except json.JSONDecodeError:
                continue
            if "errorType" in record:
                return f"{record['errorType']}: {str(record.get('errorMessage', ''))[:300]}"
        time.sleep(5)
    return None


def check_model(
    entry: dict[str, Any],
    *,
    runtime_arn: str,
    power: str,
    run_id: str,
    region: str,
    timeout_s: int,
    reasoning_level: str | None = None,
) -> ModelCheck:
    model_id = entry["modelId"]
    check = ModelCheck(
        model_id, entry["provider"], entry.get("apiFormat", "converse_stream"), reasoning_level
    )
    provider = entry["provider"]
    game_id = f"modelcheck-{run_id}-{provider}-{model_id}-{reasoning_level or 'default'}".replace(
        "/", "-"
    )
    invoke = {
        "runtime_arn": runtime_arn,
        "game_id": game_id,
        "power": power,
        "stage": "NEGOTIATION",
        "logical_turn_id": f"{game_id}:check",
        "timeout_s": timeout_s,
        "model_id": model_id,
        "provider": provider,
        **(
            {
                "reasoning_config": {
                    "level": reasoning_level,
                    "params": effective_params(entry, reasoning_level),
                }
            }
            if reasoning_level is not None
            else {}
        ),
    }
    started_ms = int(time.time() * 1000)
    try:
        first = invoke_runtime_once(
            **invoke, messages=[{"role": "user", "content": [{"text": _PROMPT}]}]
        )
        _require_tool_call(first, "first call")
        check.calls.append(_usage(model_id, provider, first))
        tool_results = [
            {
                "toolResult": {
                    "toolUseId": call["id"],
                    "status": "error",
                    "content": [{"text": _CONTINUATION}],
                }
            }
            for call in first.tool_calls
        ]
        second = invoke_runtime_once(**invoke, messages=[{"role": "user", "content": tool_results}])
        _require_tool_call(second, "continuation")
        check.calls.append(_usage(model_id, provider, second))
        check.ok = True
    except ClientError as error:
        detail = _runtime_error_detail(
            runtime_arn, _runtime_session_id(game_id, power), region, started_ms
        )
        check.error = detail or str(error)
    except (
        AgentMalformedOutputError,
        AgentTimeoutError,
        BedrockThrottlingError,
        ValueError,
    ) as error:
        check.error = f"{type(error).__name__}: {error}"
    return check


def split_selectors(arguments: list[str] | None) -> list[str]:
    """Flatten `--models` arguments, accepting comma-separated selectors as well."""
    return [
        selector.strip()
        for argument in arguments or []
        for selector in argument.split(",")
        if selector.strip()
    ]


def select_entries(
    catalog: list[dict[str, Any]], selectors: list[str] | None
) -> list[dict[str, Any]]:
    """Select entries by `provider/modelId` pair or by bare modelId (all providers)."""
    if not selectors:
        return list(catalog)
    pairs = set()
    bare = set()
    for selector in selectors:
        provider, _, model_id = selector.partition("/")
        if model_id and provider in provider_registry():
            pairs.add(entry_key({"provider": provider, "modelId": model_id}))
        else:
            bare.add(selector)
    return [entry for entry in catalog if entry_key(entry) in pairs or entry["modelId"] in bare]


def _format_report(checks: list[ModelCheck]) -> str:
    header = (
        f"{'model':<50} {'endpoint':<16} {'level':<18} {'apiFormat':<17} {'result':<6} "
        f"{'in1':>6} {'in2':>6} {'latency1ms':>10} {'latency2ms':>10} "
        f"{'cacheRead2':>10} {'cacheWrite':>10}"
    )
    lines = [header, "-" * len(header)]
    for check in checks:
        first, second = (check.calls + [{}, {}])[:2]
        lines.append(
            f"{check.model_id:<50} {check.provider:<16} {(check.reasoning_level or '-'): <18} "
            f"{check.api_format:<17} "
            f"{'OK' if check.ok else 'FAIL':<6} "
            f"{first.get('inputTokens', '-'):>6} {second.get('inputTokens', '-'):>6} "
            f"{first.get('latencyMs', '-'):>10} {second.get('latencyMs', '-'):>10} "
            f"{second.get('cacheReadInputTokens', '-'):>10} "
            f"{sum(call['cacheWriteInputTokens'] for call in check.calls):>10}"
        )
        if check.error:
            lines.append(f"    -> {check.error}")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", default="dev")
    parser.add_argument("--region", default="eu-central-1")
    parser.add_argument("--power", default="FRANCE", help="National Runtime to run checks on")
    parser.add_argument(
        "--models",
        nargs="*",
        help="provider/modelId or bare modelId selectors, space- or comma-separated (default: all)",
    )
    parser.add_argument("--timeout", type=int, default=120, help="Per-call read timeout (s)")
    parser.add_argument(
        "--reasoning-level", help="Check only this level (default: all catalog levels)"
    )
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()

    selectors = split_selectors(args.models)
    catalog = load_catalog()
    entries = select_entries(catalog, selectors)
    unknown = [selector for selector in selectors if not select_entries(catalog, [selector])]
    if unknown:
        parser.error(f"not in the model catalog: {', '.join(sorted(unknown))}")
    if args.reasoning_level and selectors:
        missing_level = [
            f"{entry['provider']}/{entry['modelId']}"
            for entry in entries
            if args.reasoning_level
            not in [level["id"] for level in entry.get("reasoning", {}).get("levels", [])]
        ]
        if missing_level:
            parser.error(
                f"reasoning level {args.reasoning_level!r} is not offered by: "
                f"{', '.join(missing_level)}"
            )
    checks_to_run = [
        (entry, level)
        for entry in entries
        for level in (
            [item["id"] for item in entry["reasoning"]["levels"]]
            if "reasoning" in entry
            else [None]
        )
        if args.reasoning_level is None or level == args.reasoning_level
    ]
    if not checks_to_run:
        parser.error(f"no selected models offer reasoning level {args.reasoning_level!r}")

    runtime_arn = _runtime_arn(args.stage, args.power, args.region)
    run_id = datetime.now(UTC).strftime("%Y%m%d%H%M%S")
    print(
        f"Checking {len(checks_to_run)} model/level combinations on {runtime_arn} (run {run_id})",
        flush=True,
    )
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        checks = list(
            executor.map(
                lambda item: check_model(
                    item[0],
                    runtime_arn=runtime_arn,
                    power=args.power,
                    run_id=run_id,
                    region=args.region,
                    timeout_s=args.timeout,
                    reasoning_level=item[1],
                ),
                checks_to_run,
            )
        )
    print(_format_report(checks))
    failed = [check for check in checks if not check.ok]
    print(f"\n{len(checks) - len(failed)}/{len(checks)} models OK")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
