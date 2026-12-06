"""Export the evaluation games as static JSON for the backend-free showcase site.

Reads the raw per-game dumps written by `scripts.collect_model_comparison` and writes the
files the SPA's static mode (`VITE_STATIC_DATA=1`) fetches instead of calling the API:

    <output>/index.json                 front-page entries, one per game
    <output>/stats.json                 model comparison metrics, computed from seats.csv
    <output>/config.json                model catalog, as served by GET /config
    <output>/games/<id>/game.json       game detail, as served by GET /games/<id>
    <output>/games/<id>/frames.json     every frame, as served by GET /games/<id>/frames

Usage: PYTHONPATH=lib python -m scripts.export_showcase_data
    [--raw-dir docs/evaluation/data/raw] [--output web/public/data]
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import shutil
from collections import defaultdict
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RAW_DIR = REPO_ROOT / "docs" / "evaluation" / "data" / "raw"
DEFAULT_OUTPUT = REPO_ROOT / "web" / "public" / "data"
CATALOG_PATH = REPO_ROOT / "lib" / "config" / "model-catalog.json"
RAW_NAME = re.compile(r"^game(?P<number>\d+)-.+\.json$")
# Static pages never call a model, so only the fields the UI displays are published.
CATALOG_FIELDS = (
    "provider",
    "modelId",
    "displayName",
    "deprecated",
    "reasoning",
    "billing",
    "inputPricePer1k",
    "outputPricePer1k",
    "cacheReadPricePer1k",
    "cacheWritePricePer1k",
)
PROVIDER_LABELS = {
    "bedrock-runtime": "Bedrock Runtime",
    "bedrock-mantle": "Bedrock Mantle",
    "ollama-cloud": "Ollama Cloud",
}


def _game_number(path: Path) -> int | None:
    match = RAW_NAME.match(path.name)
    return int(match.group("number")) if match else None


def _write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, separators=(",", ":")) + "\n", encoding="utf-8")


def public_catalog(catalog: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{key: entry[key] for key in CATALOG_FIELDS if key in entry} for entry in catalog]


def _int(row: dict[str, str], column: str) -> int:
    return int(row[column] or 0)


def _share(part: int, whole: int) -> float:
    return part / whole if whole else 0.0


def _total(rows: list[dict[str, str]], column: str) -> int:
    return sum(_int(row, column) for row in rows)


def model_stats(seats: list[dict[str, str]], catalog: list[dict[str, Any]]) -> dict[str, Any]:
    """Per-model metrics as in docs/evaluation/results.md.

    HTS is a seat's final supply centres minus the mean for its power over every seat (unscored
    seats included). A model's score is the mean over its seats.
    """
    labels = {(entry["provider"], entry["modelId"]): entry["displayName"] for entry in catalog}
    by_power: dict[str, list[int]] = defaultdict(list)
    for seat in seats:
        by_power[seat["power"]].append(_int(seat, "finalSupplyCenters"))
    baseline = {power: sum(values) / len(values) for power, values in by_power.items()}

    by_model: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    for seat in seats:
        by_model[(seat["provider"], seat["modelId"])].append(seat)

    models = []
    for (provider, model_id), rows in by_model.items():
        hts = [_int(row, "finalSupplyCenters") - baseline[row["power"]] for row in rows]
        # The collector already leaves system-default orders out of movementOrders.
        orders = _total(rows, "movementOrders")
        medium = _total(rows, "mediumOrders")
        high = _total(rows, "highOrders")
        cost = sum(float(row["costUsd"]) for row in rows)
        models.append(
            {
                "provider": provider,
                "modelId": model_id,
                "displayName": labels.get((provider, model_id), model_id),
                "scored": all(row["scored"] == "True" for row in rows),
                "seats": len(rows),
                "meanHts": sum(hts) / len(hts),
                "minHts": min(hts),
                "maxHts": max(hts),
                "costUsd": cost,
                "costPerSeatUsd": cost / len(rows),
                "eliminated": sum(row["eliminated"] == "True" for row in rows),
                "degradedQuality": _total(rows, "degradedQuality"),
                "orders": orders,
                "simpleShare": _share(orders - medium - high, orders),
                "mediumShare": _share(medium, orders),
                "highShare": _share(high, orders),
                "offensiveShare": _share(_total(rows, "offensiveOrders"), orders),
                "defensiveShare": _share(_total(rows, "defensiveOrders"), orders),
                # [succeeded, total] per move-group complexity.
                "moves": {
                    "low": [_total(rows, "movesLowSucceeded"), _total(rows, "movesLow")],
                    "medium": [_total(rows, "movesMediumSucceeded"), _total(rows, "movesMedium")],
                    "high": [_total(rows, "movesHighSucceeded"), _total(rows, "movesHigh")],
                    "all": [_total(rows, "movesSucceeded"), _total(rows, "moves")],
                },
                "seatResults": [
                    {
                        "game": _int(row, "game"),
                        "power": row["power"],
                        "finalSupplyCenters": _int(row, "finalSupplyCenters"),
                        "hts": score,
                        "winner": row["winner"] == "True",
                    }
                    for row, score in zip(rows, hts, strict=True)
                ],
            }
        )
    models.sort(key=lambda model: (-model["meanHts"], model["displayName"]))

    games: dict[int, dict[str, Any]] = defaultdict(dict)
    for seat in seats:
        games[_int(seat, "game")][seat["power"]] = {
            "finalSupplyCenters": _int(seat, "finalSupplyCenters"),
            "winner": seat["winner"] == "True",
            "model": labels.get((seat["provider"], seat["modelId"]), seat["modelId"]),
        }
    return {
        "models": models,
        "powerBaselines": dict(sorted(baseline.items())),
        "finalSupplyCenters": [
            {"game": number, "powers": powers} for number, powers in sorted(games.items())
        ],
    }


def game_detail(game_id: str, meta: dict[str, Any]) -> dict[str, Any]:
    """The GET /games/<id> body; the creator identity is never published."""
    breakdown = meta.get("spendBreakdownJson")
    detail: dict[str, Any] = {
        "gameId": game_id,
        "status": meta["status"],
        "resolvedConfig": meta["resolvedConfig"],
        "totalSpendUsd": float(meta["totalSpendUsd"]),
        "createdAt": meta["createdAt"],
        "createdBy": "",
    }
    if isinstance(meta.get("stats"), dict):
        detail["stats"] = meta["stats"]
    if isinstance(breakdown, str):
        detail["spendBreakdown"] = json.loads(breakdown)
    return detail


def frame_list(frames: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ordered = sorted(frames, key=lambda frame: frame["SK"])
    return [
        {
            "sequence": frame["SK"].removeprefix("FRAME#"),
            "type": frame["type"],
            "phase": frame["phase"],
            "timestamp": frame["timestamp"],
            "payload": frame["payload"],
        }
        for frame in ordered
    ]


def index_entry(
    number: int, game_id: str, meta: dict[str, Any], catalog: list[dict[str, Any]]
) -> dict[str, Any]:
    labels = {(entry["provider"], entry["modelId"]): entry["displayName"] for entry in catalog}
    powers = meta["resolvedConfig"]["powers"]
    stats = meta.get("stats", {})
    return {
        "number": number,
        "gameId": game_id,
        "status": meta["status"],
        "endReason": stats.get("endReason", ""),
        "winners": stats.get("winners", []),
        "turnCount": stats.get("turnCount"),
        "createdAt": meta["createdAt"],
        "endedAt": stats.get("endedAt", ""),
        "models": {
            power: labels.get((selection["provider"], selection["modelId"]), selection["modelId"])
            for power, selection in sorted(powers.items())
        },
    }


def export(raw_dir: Path, output: Path) -> list[dict[str, Any]]:
    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    raw_files = sorted(
        (path for path in raw_dir.glob("game*.json") if _game_number(path) is not None),
        key=lambda path: _game_number(path) or 0,
    )
    if not raw_files:
        raise SystemExit(f"No game*.json dumps found in {raw_dir}")

    if output.exists():
        shutil.rmtree(output)
    entries = []
    for path in raw_files:
        number = _game_number(path) or 0
        raw = json.loads(path.read_text(encoding="utf-8"))
        game_id = raw["gameId"]
        _write_json(output / "games" / game_id / "game.json", game_detail(game_id, raw["meta"]))
        _write_json(
            output / "games" / game_id / "frames.json", {"frames": frame_list(raw["frames"])}
        )
        entries.append(index_entry(number, game_id, raw["meta"], catalog))

    _write_json(output / "index.json", {"games": entries})
    seats_csv = raw_dir.parent / "seats.csv"
    if seats_csv.exists():
        with seats_csv.open(encoding="utf-8", newline="") as seats_file:
            _write_json(
                output / "stats.json", model_stats(list(csv.DictReader(seats_file)), catalog)
            )
    providers = sorted({entry["provider"] for entry in catalog})
    _write_json(
        output / "config.json",
        {
            "modelCatalog": public_catalog(catalog),
            "providers": [
                {
                    "provider": provider,
                    "label": PROVIDER_LABELS.get(provider, provider),
                    "external": False,
                    "enabled": True,
                }
                for provider in providers
            ],
        },
    )
    return entries


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-dir", type=Path, default=DEFAULT_RAW_DIR)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    entries = export(args.raw_dir, args.output)
    print(f"wrote {len(entries)} games to {args.output}")


if __name__ == "__main__":
    main()
