"""Regenerate ``lib/config/model-cost-profile.json`` from the games of a deployed stage.

The pre-flight cost estimate (``lib/api/cost_estimate.py``) prices measured per-model token usage
per logical turn instead of guessing. This script measures it: it reads every game's frames,
reduces them to one record per logical turn (the same de-duplication the spend breakdown uses),
fits per model and turn kind how the prompt grows with the season index, and measures how often
each kind of turn occurs per power. Finally it backtests the estimator against the completed
games to set the min/max spread.

Usage: PYTHONPATH=lib python -m scripts.build_cost_profile --stage prod [--stage dev]
           [--prompt-version v2] [--output PATH]

``--prompt-version`` keeps only games run with that prompt version. Token consumption changes
whenever the prompts or the agent's context handling change, so a profile should be measured on
games that ran the current behaviour.

Only frames that carry ``tokenUsage`` contribute; games recorded before that telemetry existed
are skipped. (``PYTHONPATH=lib`` is needed because agents/api/config live under ``lib/``.)
"""

from __future__ import annotations

import argparse
import json
import statistics
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any

import boto3

from agents.runtime_bridge.client import RuntimeModelInvocation
from agents.runtime_bridge.usage import compute_cost_usd
from api.cost_estimate import DIARY, NARRATION, NEGOTIATION, ORDERS, PROFILE_PATH, estimate_cost
from api.get_game import _count, _frame_actor, _logical_turn_key
from scripts.report_game import fetch_frames
from scripts.run_smoke_game import _physical_resource_id

# Mirrors NARRATOR_MODEL_ID in cdk/lib/agent-stack.ts.
NARRATOR_MODEL_ID = "global.anthropic.claude-haiku-5-5"

_KIND_BY_FRAME_TYPE = {
    "MESSAGE": NEGOTIATION,
    "NEGOTIATION_READY": NEGOTIATION,
    "NEGOTIATION_PASS": NEGOTIATION,
    "ORDER_SUBMITTED": ORDERS,
    "DEGRADED_EVENT": ORDERS,
    "DIARY_ENTRY": DIARY,
    "NARRATION": NARRATION,
}
_USAGE_KEYS = (
    "modelCallCount",
    "inputTokens",
    "outputTokens",
    "cacheReadInputTokens",
    "cacheWriteInputTokens",
)
_SEASONS = {"SPRING": 0, "FALL": 1, "WINTER": 2}
_MIN_TURNS_PER_ENTRY = 8
_MIN_BACKTEST_GAMES = 5
_REGION = "eu-central-1"
_NARRATOR_PROVIDER = "bedrock-runtime"


def _season_index(phase: str) -> int:
    year, season, _ = phase.split("-")
    return (int(year) - 1901) * 3 + _SEASONS[season]


def _turn_key(frame: dict[str, Any], payload: dict[str, Any], usage: dict[str, Any]) -> str:
    """Identify the logical turn behind a frame.

    Negotiation frames are keyed by identical usage within a phase and power, because legacy
    NEGOTIATION_READY frames carry no round and would otherwise count their turn a second time.
    """
    if _KIND_BY_FRAME_TYPE[frame["type"]] == NEGOTIATION:
        signature = sorted((key, _count(usage, key)) for key in _USAGE_KEYS)
        return f"{frame['phase']}:{_frame_actor(frame, payload)}:{signature}"
    return _logical_turn_key(frame, payload)


def collect_turns(
    frames: Iterable[dict[str, Any]], config: Mapping[str, Any]
) -> list[dict[str, Any]]:
    """Reduce a game's frames to one record per logical turn that made a model call."""
    power_models = {power: item["modelId"] for power, item in config["powers"].items()}
    power_providers = {power: item["provider"] for power, item in config["powers"].items()}
    latest: dict[str, tuple[dict[str, Any], dict[str, Any], dict[str, Any]]] = {}
    for frame in frames:
        payload = frame.get("payload", {})
        usage = payload.get("tokenUsage") if isinstance(payload, dict) else None
        if frame["type"] not in _KIND_BY_FRAME_TYPE or not isinstance(usage, dict):
            continue
        if _count(usage, "modelCallCount"):
            latest[_turn_key(frame, payload, usage)] = (frame, payload, usage)
    turns = []
    for frame, payload, usage in latest.values():
        kind = _KIND_BY_FRAME_TYPE[frame["type"]]
        actor = _frame_actor(frame, payload)
        model_id = usage.get("modelId") or (
            NARRATOR_MODEL_ID if kind == NARRATION else power_models.get(actor)
        )
        if model_id is None:
            continue
        provider = usage.get("provider") or (
            _NARRATOR_PROVIDER if kind == NARRATION else power_providers.get(actor)
        )
        turns.append(
            {
                "kind": kind,
                "model": model_id,
                "provider": provider,
                "phase": frame["phase"],
                "phaseType": frame["phase"].split("-")[2][0],
                "index": _season_index(frame["phase"]),
                "actor": actor,
                "calls": _count(usage, "modelCallCount"),
                "input": _count(usage, "inputTokens"),
                "output": _count(usage, "outputTokens"),
                "cacheRead": _count(usage, "cacheReadInputTokens"),
                "cacheWrite": _count(usage, "cacheWriteInputTokens"),
            }
        )
    return turns


def turn_cost(turn: Mapping[str, Any]) -> float | None:
    cost, _ = compute_cost_usd(
        [
            RuntimeModelInvocation(
                invocation_id="",
                model_id=turn["model"],
                provider=turn.get("provider"),
                input_tokens=turn["input"],
                output_tokens=turn["output"],
                cache_read_input_tokens=turn["cacheRead"],
                cache_write_input_tokens=turn["cacheWrite"],
                latency_ms=0,
            )
        ]
    )
    return float(cost) if cost is not None else None


def _percentile(values: Sequence[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(fraction * len(ordered)))]


def _fit_line(xs: Sequence[float], ys: Sequence[float]) -> tuple[float, float]:
    """Least-squares intercept and slope."""
    mean_x, mean_y = statistics.fmean(xs), statistics.fmean(ys)
    variance = sum((x - mean_x) ** 2 for x in xs)
    slope = (
        sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True)) / variance
        if variance
        else 0.0
    )
    return mean_y - slope * mean_x, slope


def fit_entry(turns: Sequence[Mapping[str, Any]]) -> dict[str, float]:
    """Fit prompt and cache sizes against season index; average the other per-turn quantities.

    Cache hits are fitted separately from the prompt because they are rare early in a game and
    common late, which changes the price per prompt token.
    """
    indexes = [turn["index"] for turn in turns]
    inputs = [turn["input"] for turn in turns]
    entry: dict[str, float] = {
        "turns": len(turns),
        "calls": round(statistics.fmean(turn["calls"] for turn in turns), 2),
        "output": round(statistics.fmean(turn["output"] for turn in turns)),
        "inputMin": round(_percentile(inputs, 0.05)),
        "inputMax": round(_percentile(inputs, 0.95)),
    }
    for key, field in (
        ("input", "input"),
        ("cacheRead", "cacheRead"),
        ("cacheWrite", "cacheWrite"),
    ):
        intercept, slope = _fit_line(indexes, [turn[field] for turn in turns])
        entry[f"{key}Intercept"] = round(intercept)
        entry[f"{key}Slope"] = round(slope)
    return entry


def measure_activity(games: Sequence[Mapping[str, Any]]) -> dict[str, float]:
    """Frequency of each turn kind per power, relative to its movement-phase order turns."""
    counts: Counter[tuple[str, str]] = Counter()
    negotiation_ratio = []
    movement_phases: set[tuple[str, str]] = set()
    narrations = 0
    for game in games:
        rounds = game["config"]["timing"]["maxNegotiationRounds"]
        for turn in game["turns"]:
            counts[(turn["kind"], turn["phaseType"])] += 1
            if turn["kind"] == NARRATION:
                narrations += 1
            elif turn["kind"] == ORDERS and turn["phaseType"] == "M":
                movement_phases.add((game["id"], turn["phase"]))
        negotiation = sum(1 for t in game["turns"] if t["kind"] == NEGOTIATION)
        orders = sum(1 for t in game["turns"] if t["kind"] == ORDERS and t["phaseType"] == "M")
        if orders:
            negotiation_ratio.append((negotiation / rounds, orders))
    movement_orders = counts[(ORDERS, "M")]
    return {
        "negotiationRoundFraction": round(
            sum(n for n, _ in negotiation_ratio) / sum(o for _, o in negotiation_ratio), 3
        ),
        "diaryPerMovementPhase": round(counts[(DIARY, "M")] / movement_orders, 3),
        "retreatOrdersPerMovementPhase": round(counts[(ORDERS, "R")] / movement_orders, 3),
        "diaryPerAdjustmentPhase": round(counts[(DIARY, "A")] / (movement_orders / 2), 3),
        "ordersPerAdjustmentPhase": round(counts[(ORDERS, "A")] / (movement_orders / 2), 3),
        "narrationsPerMovementPhase": round(narrations / len(movement_phases), 3),
    }


def backtest_ratios(games: Sequence[Mapping[str, Any]], profile: Mapping[str, Any]) -> list[float]:
    """Actual over estimated cost for each completed game whose every turn has known pricing.

    Expects a profile whose range is neutral (1.0), so the estimate is the expected cost.
    """
    ratios = []
    for game in games:
        costs = [turn_cost(turn) for turn in game["turns"]]
        if game["status"] != "COMPLETED" or None in costs:
            continue
        estimated = estimate_cost(game["config"], profile)["minimum"]
        actual = sum(cost for cost in costs if cost is not None)
        if estimated > 0 and actual > 0:
            ratios.append(actual / estimated)
    return ratios


def build_profile(
    games: Sequence[Mapping[str, Any]], stages: Sequence[str], prompt_version: str | None = None
) -> dict[str, Any]:
    by_model_kind: dict[str, dict[str, list[Mapping[str, Any]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    by_kind: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for game in games:
        for turn in game["turns"]:
            if turn_cost(dict(turn, input=0, output=0, cacheRead=0, cacheWrite=0)) is None:
                continue  # Models retired from the catalog can no longer be priced or configured.
            by_model_kind[turn["model"]][turn["kind"]].append(turn)
            by_kind[turn["kind"]].append(turn)
    profile: dict[str, Any] = {
        "source": {
            "stages": list(stages),
            **({"promptVersion": prompt_version} if prompt_version else {}),
            "games": len(games),
            "logicalTurns": sum(len(game["turns"]) for game in games),
        },
        "narratorModelId": NARRATOR_MODEL_ID,
        "activity": measure_activity(games),
        "range": {"low": 1.0, "high": 1.0},
        "default": {kind: fit_entry(turns) for kind, turns in sorted(by_kind.items())},
        "models": {
            model_id: {
                kind: fit_entry(turns)
                for kind, turns in sorted(kinds.items())
                if len(turns) >= _MIN_TURNS_PER_ENTRY
            }
            for model_id, kinds in sorted(by_model_kind.items())
        },
    }
    ratios = backtest_ratios(games, profile)
    if len(ratios) >= _MIN_BACKTEST_GAMES:
        profile["range"] = {
            "low": round(_percentile(ratios, 0.1), 2),
            "high": round(_percentile(ratios, 0.9), 2),
        }
    profile["source"]["backtestGames"] = len(ratios)
    return profile


def _decimal_to_number(value: Decimal) -> int | float:
    return int(value) if value == value.to_integral_value() else float(value)


def _has_complete_telemetry(frames: Sequence[Mapping[str, Any]], turns: Sequence[Any]) -> bool:
    """Games recorded before token telemetry existed (or partly so) would skew the counts."""
    submitted = sum(1 for frame in frames if frame["type"] == "ORDER_SUBMITTED")
    measured = sum(1 for turn in turns if turn["kind"] == ORDERS)
    return submitted >= 1 and measured >= 0.95 * submitted


def load_games(stage: str, prompt_version: str | None = None) -> list[dict[str, Any]]:
    games_table = _physical_resource_id(
        f"AiDiplomacy-Data-{stage}", "Games", "AWS::DynamoDB::Table", _REGION
    )
    frames_table = _physical_resource_id(
        f"AiDiplomacy-Data-{stage}", "Frames", "AWS::DynamoDB::Table", _REGION
    )
    table = boto3.resource("dynamodb", region_name=_REGION).Table(games_table)
    scan: dict[str, Any] = {
        "FilterExpression": "SK = :meta",
        "ExpressionAttributeValues": {":meta": "META"},
    }
    items: list[dict[str, Any]] = []
    while True:
        response = table.scan(**scan)
        items.extend(response["Items"])
        if "LastEvaluatedKey" not in response:
            break
        scan["ExclusiveStartKey"] = response["LastEvaluatedKey"]
    games = []
    for item in items:
        game_id = item["PK"].removeprefix("GAME#")
        config = json.loads(json.dumps(item["resolvedConfig"], default=_decimal_to_number))
        if prompt_version and config.get("promptVersion") != prompt_version:
            continue
        frames = fetch_frames(frames_table, game_id)
        turns = collect_turns(frames, config)
        if _has_complete_telemetry(frames, turns):
            games.append(
                {"id": game_id, "status": item["status"], "config": config, "turns": turns}
            )
    return games


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", action="append", dest="stages")
    parser.add_argument("--prompt-version")
    parser.add_argument("--output", type=Path, default=PROFILE_PATH)
    args = parser.parse_args()
    stages = args.stages or ["dev"]
    games = [game for stage in stages for game in load_games(stage, args.prompt_version)]
    profile = build_profile(games, stages, args.prompt_version)
    args.output.write_text(json.dumps(profile, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Wrote {args.output}: {profile['source']} range={profile['range']}")


if __name__ == "__main__":
    main()
