"""Collect per-seat data for the model comparison experiment.

See docs/evaluation/model-comparison-experiment.md. For each finished game, saves the raw META
item and every replay frame as JSON, then derives flat CSV tables for analysis:

- ``seats.csv``: one row per game and power with the model, final standing, degraded events by
  reason and stage, token usage and estimated cost, and order statistics.
- ``games.csv``: one row per game with its outcome, duration, spend, and the config controls.
- ``sc_timeline.csv``: supply-center and unit counts per power at every BOARD_STATE frame.

Game numbers follow the order of ``--game-id`` (game 1 first). Games that are still running are
skipped, since their frames are incomplete.

Usage: PYTHONPATH=lib python -m scripts.collect_model_comparison --stage prod \\
    --game-id <game-1-id> --game-id <game-2-id> ...

(`PYTHONPATH=lib` is needed because agents/api/config live under `lib/` — see pyproject.toml.)
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import boto3

from api.get_game import _add_usage, _empty_spend, _frame_actor, _logical_turn_key
from scripts.report_game import fetch_frames
from scripts.run_smoke_game import _physical_resource_id

# The tree export_showcase_data reads its raw games from (its DEFAULT_RAW_DIR is `<this>/raw`).
DEFAULT_OUT_DIR = Path("docs/evaluation/data")
TERMINAL_STATUSES = frozenset({"COMPLETED", "FAILED", "ABORTED", "BUDGET_STOPPED"})
DEFAULT_UNSCORED_MODELS = ("qwen.qwen3-32b",)

MOVEMENT_TYPES = frozenset({"HOLD", "MOVE", "SUPPORT", "CONVOY_MOVE", "CONVOY_TRANSPORT"})
MOVER_TYPES = frozenset({"MOVE", "CONVOY_MOVE"})
COMPLEXITY_LEVELS = ("Low", "Medium", "High")
DEGRADED_REASONS = (
    "ILLEGAL_ORDER",
    "MALFORMED_OUTPUT",
    "TIMEOUT",
    "UNEXPECTED_ERROR",
    "AGENT_BUSY",
    "PROVIDER_NOT_CONFIGURED",
    "PROVIDER_AUTH_FAILED",
    "PROVIDER_POLICY_VIOLATION",
)
# Reasons the experiment scores as model quality; the rest are infrastructure or provider side.
QUALITY_REASONS = frozenset({"ILLEGAL_ORDER", "MALFORMED_OUTPUT", "TIMEOUT"})
DEGRADED_STAGES = ("NEGOTIATION", "ORDERS", "DIARY", "RETREATS", "BUILDS")

SEAT_COLUMNS = (
    "game",
    "gameId",
    "gameStatus",
    "endReason",
    "power",
    "provider",
    "modelId",
    "scored",
    "finalSupplyCenters",
    "rank",
    "peakSupplyCenters",
    "winner",
    "eliminated",
    "eliminatedPhase",
    "phasesActive",
    "requests",
    "modelCalls",
    "failedCalls",
    "inputTokens",
    "outputTokens",
    "cacheReadTokens",
    "cacheWriteTokens",
    "costUsd",
    "unpricedRequests",
    "degradedTotal",
    "degradedQuality",
    "degradedInfra",
    "degradedSalvage",
    *(f"degraded_{reason}" for reason in DEGRADED_REASONS),
    *(f"degradedStage_{stage}" for stage in DEGRADED_STAGES),
    "movementOrders",
    "systemDefaultOrders",
    "mediumOrders",
    "highOrders",
    "mediumHighShare",
    "offensiveOrders",
    "defensiveOrders",
    "moves",
    "movesSucceeded",
    *(f"moves{level}{suffix}" for level in COMPLEXITY_LEVELS for suffix in ("", "Succeeded")),
    "supports",
    "supportsCut",
)
GAME_COLUMNS = (
    "game",
    "gameId",
    "status",
    "endReason",
    "winners",
    "createdAt",
    "startedAt",
    "endedAt",
    "durationMinutes",
    "frames",
    "boardStates",
    "totalSpendUsd",
    "estimatedSpendUsd",
    "narratorCostUsd",
    "narratorDegraded",
    "maxGameTurns",
    "controls",
)
TIMELINE_COLUMNS = ("game", "gameId", "frame", "phase", "power", "supplyCenters", "units")


def fetch_game(stage: str, region: str, game_id: str) -> dict[str, Any]:
    """Fetch a game's META item and all frames from DynamoDB."""
    games_table_name = _physical_resource_id(
        f"AiDiplomacy-Data-{stage}", "Games", "AWS::DynamoDB::Table", region
    )
    frames_table_name = _physical_resource_id(
        f"AiDiplomacy-Data-{stage}", "Frames", "AWS::DynamoDB::Table", region
    )
    table = boto3.resource("dynamodb", region_name=region).Table(games_table_name)
    meta = table.get_item(Key={"PK": f"GAME#{game_id}", "SK": "META"}).get("Item")
    if meta is None:
        raise LookupError(f"Game {game_id} not found in stage {stage}")
    # The creator's Cognito subject is an account identifier the analysis does not need.
    meta.pop("createdBy", None)
    return {
        "gameId": game_id,
        "meta": meta,
        "frames": fetch_frames(frames_table_name, game_id, region),
    }


def _json_default(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    raise TypeError(f"Cannot serialize {type(value).__name__}")


def _number(value: Any) -> float:
    return float(value) if isinstance(value, int | float | Decimal) else 0.0


def _payload(frame: Mapping[str, Any]) -> Mapping[str, Any]:
    payload = frame.get("payload")
    return payload if isinstance(payload, Mapping) else {}


def final_standings(frames: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """Final supply centers per power: the GAME_END standings, else the last BOARD_STATE."""
    for frame in reversed(frames):
        if frame.get("type") == "GAME_END":
            standings = _payload(frame).get("standings")
            if isinstance(standings, list):
                return {str(s["power"]): int(s["supplyCenters"]) for s in standings}
    for frame in reversed(frames):
        if frame.get("type") == "BOARD_STATE":
            centers = _payload(frame).get("supplyCenters", {})
            return {power: len(territories) for power, territories in centers.items()}
    return {}


def competition_ranks(standings: Mapping[str, int]) -> dict[str, int]:
    """Rank by supply centers, descending; tied powers share the better rank."""
    return {
        power: 1 + sum(other > centers for other in standings.values())
        for power, centers in standings.items()
    }


def _elimination_phases(frames: Iterable[Mapping[str, Any]]) -> dict[str, str]:
    phases: dict[str, str] = {}
    for frame in frames:
        if frame.get("type") == "ELIMINATION":
            for power in _payload(frame).get("powers", []):
                phases.setdefault(str(power), str(frame.get("phase", "")))
    return phases


def _peak_supply_centers(frames: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    peaks: dict[str, int] = {}
    for frame in frames:
        if frame.get("type") == "BOARD_STATE":
            for power, territories in _payload(frame).get("supplyCenters", {}).items():
                peaks[power] = max(peaks.get(power, 0), len(territories))
    return peaks


def _logical_turns(
    frames: Iterable[Mapping[str, Any]],
) -> dict[str, tuple[str, str, Mapping[str, Any]]]:
    """One (actor, phase, usage) per agent request, mirroring the API's spend breakdown.

    Unlike the API, requests that never completed a model call are kept: they carry the failed
    call count of a timed-out turn.
    """
    turns: dict[str, tuple[str, str, Mapping[str, Any]]] = {}
    for frame in frames:
        payload = _payload(frame)
        usage = payload.get("tokenUsage")
        if isinstance(usage, Mapping):
            turns[_logical_turn_key(dict(frame), dict(payload))] = (
                _frame_actor(dict(frame), dict(payload)),
                str(frame.get("phase", "")),
                usage,
            )
    return turns


def _usage_by_actor(frames: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    by_actor: dict[str, dict[str, Any]] = {}
    for actor, phase, usage in _logical_turns(frames).values():
        row = by_actor.setdefault(
            actor,
            {"spend": _empty_spend(), "phases": set(), "requests": 0, "failedCalls": 0},
        )
        row["phases"].add(phase)
        row["requests"] += 1
        row["failedCalls"] += int(_number(usage.get("failedCallCount")))
        if _number(usage.get("modelCallCount")):
            _add_usage(row["spend"], dict(usage))
    return by_actor


def _degraded_by_power(
    frames: Iterable[Mapping[str, Any]],
) -> tuple[dict[str, dict[str, int]], int]:
    """Count a seat's degraded events by reason, stage, and fallback; narration is counted apart."""
    counts: dict[str, Counter[str]] = {}
    narrator = 0
    for frame in frames:
        if frame.get("type") != "DEGRADED_EVENT":
            continue
        payload = _payload(frame)
        if payload.get("stage") == "NARRATION":
            narrator += 1
            continue
        power_counts = counts.setdefault(str(payload.get("power")), Counter())
        power_counts["total"] += 1
        power_counts[f"reason:{payload.get('reason')}"] += 1
        power_counts[f"stage:{payload.get('stage')}"] += 1
        if payload.get("fallback") == "SALVAGE":
            power_counts["salvage"] += 1
    return {power: dict(counter) for power, counter in counts.items()}, narrator


def _order_stats(frames: Iterable[Mapping[str, Any]]) -> dict[str, Counter[str]]:
    stats: dict[str, Counter[str]] = {}
    for frame in frames:
        if frame.get("type") != "RESOLUTION" or not isinstance(frame.get("payload"), list):
            continue
        for record in frame["payload"]:
            if record.get("type") not in MOVEMENT_TYPES:
                continue
            counter = stats.setdefault(str(record.get("power")), Counter())
            result = str(record.get("result", ""))
            if record.get("attributedTo") == "SYSTEM_DEFAULT":
                counter["systemDefault"] += 1
                continue
            counter["movement"] += 1
            counter[f"complexity:{record.get('complexity')}"] += 1
            counter[f"classification:{record.get('classification')}"] += 1
            if record["type"] in MOVER_TYPES:
                counter["moves"] += 1
                succeeded = result.startswith("succeeded")
                counter["movesSucceeded"] += succeeded
                level = str(record.get("complexity", "")).capitalize()
                if level in COMPLEXITY_LEVELS:
                    counter[f"moves{level}"] += 1
                    counter[f"moves{level}Succeeded"] += succeeded
            if record["type"] == "SUPPORT":
                counter["supports"] += 1
                counter["supportsCut"] += result.startswith("support cut")
    return stats


def build_seat_rows(
    game_number: int, game: Mapping[str, Any], unscored_models: Iterable[str]
) -> list[dict[str, Any]]:
    meta, frames = game["meta"], game["frames"]
    standings = final_standings(frames)
    ranks = competition_ranks(standings)
    eliminated_in = _elimination_phases(frames)
    peaks = _peak_supply_centers(frames)
    usage = _usage_by_actor(frames)
    degraded, _ = _degraded_by_power(frames)
    orders = _order_stats(frames)
    winners = set(meta.get("stats", {}).get("winners", []))
    unscored = set(unscored_models)

    rows: list[dict[str, Any]] = []
    for power, seat in sorted(meta["resolvedConfig"]["powers"].items()):
        seat_usage = usage.get(power, {"spend": _empty_spend(), "phases": set(), "requests": 0})
        spend = seat_usage["spend"]
        seat_degraded = degraded.get(power, {})
        seat_orders = orders.get(power, Counter())
        medium = seat_orders["complexity:MEDIUM"]
        high = seat_orders["complexity:HIGH"]
        movement = seat_orders["movement"]
        final_centers = standings.get(power, 0)
        row: dict[str, Any] = {
            "game": game_number,
            "gameId": game["gameId"],
            "gameStatus": meta.get("status"),
            "endReason": meta.get("stats", {}).get("endReason", ""),
            "power": power,
            "provider": seat.get("provider"),
            "modelId": seat.get("modelId"),
            "scored": seat.get("modelId") not in unscored,
            "finalSupplyCenters": final_centers,
            "rank": ranks.get(power, ""),
            "peakSupplyCenters": peaks.get(power, 0),
            "winner": power in winners,
            "eliminated": final_centers == 0,
            "eliminatedPhase": eliminated_in.get(power, ""),
            "phasesActive": len(seat_usage["phases"]),
            "requests": seat_usage["requests"],
            "modelCalls": spend["invocations"],
            "failedCalls": seat_usage.get("failedCalls", 0),
            "inputTokens": spend["inputTokens"],
            "outputTokens": spend["outputTokens"],
            "cacheReadTokens": spend["cacheReadInputTokens"],
            "cacheWriteTokens": spend["cacheWriteInputTokens"],
            "costUsd": round(float(spend["costUsd"]), 6),
            "unpricedRequests": spend["unpricedLogicalTurns"],
            "degradedTotal": seat_degraded.get("total", 0),
            "degradedQuality": sum(
                seat_degraded.get(f"reason:{reason}", 0) for reason in QUALITY_REASONS
            ),
            "degradedInfra": seat_degraded.get("total", 0)
            - sum(seat_degraded.get(f"reason:{reason}", 0) for reason in QUALITY_REASONS),
            "degradedSalvage": seat_degraded.get("salvage", 0),
            "movementOrders": movement,
            "systemDefaultOrders": seat_orders["systemDefault"],
            "mediumOrders": medium,
            "highOrders": high,
            "mediumHighShare": round((medium + high) / movement, 4) if movement else "",
            "offensiveOrders": seat_orders["classification:OFFENSIVE"],
            "defensiveOrders": seat_orders["classification:DEFENSIVE"],
            "moves": seat_orders["moves"],
            "movesSucceeded": seat_orders["movesSucceeded"],
            **{
                f"moves{level}{suffix}": seat_orders[f"moves{level}{suffix}"]
                for level in COMPLEXITY_LEVELS
                for suffix in ("", "Succeeded")
            },
            "supports": seat_orders["supports"],
            "supportsCut": seat_orders["supportsCut"],
        }
        for reason in DEGRADED_REASONS:
            row[f"degraded_{reason}"] = seat_degraded.get(f"reason:{reason}", 0)
        for stage in DEGRADED_STAGES:
            row[f"degradedStage_{stage}"] = seat_degraded.get(f"stage:{stage}", 0)
        rows.append(row)
    return rows


def _minutes_between(start: str | None, end: str | None) -> float | str:
    if not start or not end:
        return ""
    return round(
        (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds() / 60, 1
    )


def build_game_row(game_number: int, game: Mapping[str, Any]) -> dict[str, Any]:
    meta, frames = game["meta"], game["frames"]
    stats = meta.get("stats", {})
    config = meta["resolvedConfig"]
    controls = {key: value for key, value in config.items() if key != "powers"}
    # Games created before the rename stored the same text as promptOverride.
    controls["additionalInstructions"] = sorted(
        power
        for power, seat in config["powers"].items()
        if (seat.get("additionalInstructions") or seat.get("promptOverride")) is not None
    )
    usage = _usage_by_actor(frames)
    _, narrator_degraded = _degraded_by_power(frames)
    started = frames[0].get("timestamp") if frames else None
    ended = frames[-1].get("timestamp") if frames else None
    return {
        "game": game_number,
        "gameId": game["gameId"],
        "status": meta.get("status"),
        "endReason": stats.get("endReason", ""),
        "winners": " ".join(stats.get("winners", [])),
        "createdAt": meta.get("createdAt"),
        "startedAt": started,
        "endedAt": ended,
        "durationMinutes": _minutes_between(started, ended),
        "frames": len(frames),
        "boardStates": sum(frame.get("type") == "BOARD_STATE" for frame in frames),
        "totalSpendUsd": round(_number(meta.get("totalSpendUsd")), 6),
        "estimatedSpendUsd": round(
            sum(float(entry["spend"]["costUsd"]) for entry in usage.values()), 6
        ),
        "narratorCostUsd": round(
            float(usage.get("NARRATOR", {"spend": {"costUsd": 0}})["spend"]["costUsd"]), 6
        ),
        "narratorDegraded": narrator_degraded,
        "maxGameTurns": config.get("timing", {}).get("maxGameTurns"),
        "controls": json.dumps(controls, sort_keys=True, default=_json_default),
    }


def build_timeline_rows(game_number: int, game: Mapping[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for frame in game["frames"]:
        if frame.get("type") != "BOARD_STATE":
            continue
        payload = _payload(frame)
        centers = payload.get("supplyCenters", {})
        units = Counter(unit["power"] for unit in payload.get("units", []))
        for power in sorted(set(centers) | set(units)):
            rows.append(
                {
                    "game": game_number,
                    "gameId": game["gameId"],
                    "frame": frame.get("SK", ""),
                    "phase": frame.get("phase", ""),
                    "power": power,
                    "supplyCenters": len(centers.get(power, [])),
                    "units": units.get(power, 0),
                }
            )
    return rows


def write_csv(path: Path, columns: Sequence[str], rows: Iterable[Mapping[str, Any]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def _load_or_fetch(
    stage: str, region: str, game_number: int, game_id: str, raw_dir: Path, refresh: bool
) -> dict[str, Any] | None:
    raw_path = raw_dir / f"game{game_number}-{game_id}.json"
    if raw_path.exists() and not refresh:
        game: dict[str, Any] = json.loads(raw_path.read_text(encoding="utf-8"))
        return game
    game = fetch_game(stage, region, game_id)
    status = game["meta"].get("status")
    if status not in TERMINAL_STATUSES:
        print(f"Game {game_number} ({game_id}) is {status}; skipping.", file=sys.stderr)
        return None
    raw_path.write_text(json.dumps(game, default=_json_default), encoding="utf-8")
    return game


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", required=True)
    parser.add_argument("--region", default="eu-central-1")
    parser.add_argument(
        "--game-id",
        action="append",
        required=True,
        dest="game_ids",
        help="Repeat once per game, in experiment game order (game 1 first).",
    )
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument(
        "--unscored-model",
        action="append",
        dest="unscored_models",
        help=f"modelId whose seats are not scored (default: {', '.join(DEFAULT_UNSCORED_MODELS)}).",
    )
    parser.add_argument("--refresh", action="store_true", help="Re-fetch games already saved.")
    args = parser.parse_args()
    unscored_models = args.unscored_models or list(DEFAULT_UNSCORED_MODELS)

    raw_dir = args.out_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    seat_rows: list[dict[str, Any]] = []
    game_rows: list[dict[str, Any]] = []
    timeline_rows: list[dict[str, Any]] = []
    for game_number, game_id in enumerate(args.game_ids, start=1):
        game = _load_or_fetch(args.stage, args.region, game_number, game_id, raw_dir, args.refresh)
        if game is None:
            continue
        seat_rows += build_seat_rows(game_number, game, unscored_models)
        game_rows.append(build_game_row(game_number, game))
        timeline_rows += build_timeline_rows(game_number, game)

    write_csv(args.out_dir / "seats.csv", SEAT_COLUMNS, seat_rows)
    write_csv(args.out_dir / "games.csv", GAME_COLUMNS, game_rows)
    write_csv(args.out_dir / "sc_timeline.csv", TIMELINE_COLUMNS, timeline_rows)
    if len({row["controls"] for row in game_rows}) > 1:
        print("WARNING: games differ in their config controls; see games.csv.", file=sys.stderr)
    print(f"Collected {len(game_rows)} game(s), {len(seat_rows)} seat(s) into {args.out_dir}/")


if __name__ == "__main__":
    main()
