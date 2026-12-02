"""Export a deployed game's replay frames to a JSON file for the map animation exporter.

Usage:
    PYTHONPATH=lib python -m scripts.export_game_frames --stage dev --game-id <game-id> \
        --output frames.json
    (cd web && npm run export:animation -- --frames ../frames.json --output game.webp)

(`PYTHONPATH=lib` is needed because agents/api/config live under `lib/` — see pyproject.toml.)
"""

from __future__ import annotations

import argparse
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from scripts.report_game import fetch_frames
from scripts.run_smoke_game import _physical_resource_id


def _json_default(value: object) -> Any:
    """Serialise DynamoDB numbers: whole numbers as ints, everything else as floats."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def write_frames(frames: list[dict[str, Any]], output: Path) -> None:
    output.write_text(json.dumps(frames, default=_json_default, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", default="dev")
    parser.add_argument("--region", default="eu-central-1")
    parser.add_argument("--game-id", required=True)
    parser.add_argument("--output", type=Path, default=Path("frames.json"))
    args = parser.parse_args()

    frames_table_name = _physical_resource_id(
        f"AiDiplomacy-Data-{args.stage}", "Frames", "AWS::DynamoDB::Table", args.region
    )
    frames = fetch_frames(frames_table_name, args.game_id, args.region)
    write_frames(frames, args.output)
    print(f"wrote {len(frames)} frames to {args.output}")


if __name__ == "__main__":
    main()
