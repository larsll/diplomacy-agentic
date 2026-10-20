"""List a deployed game's MEDIUM and HIGH complexity movement orders (ADR 0010) as a markdown table.

Reads the game's frames and prints every movement-phase order graded MEDIUM or HIGH, with one
column per part of the order. The engine stamps each movement record with the ordered unit's
``unitType``; for older records (written before ``attributedTo`` existed, when any ``unitType``
was an unchecked agent value) it is read from the BOARD_STATE frame that precedes each
RESOLUTION frame (the board the orders were given on).
A support-hold has Destination equal to Source, as the order requires a destination.

Usage: PYTHONPATH=lib python -m scripts.game_complexity_report --stage dev --game-id <game-id>

Records written before ``attributedTo`` existed stamped ``source`` with ``AGENT`` or
``SYSTEM_DEFAULT``, overwriting the supported or convoyed territory of SUPPORT and
CONVOY_TRANSPORT orders. For those legacy records the script recovers the territory from the
MOVE / CONVOY_MOVE record in the same phase with the same destination; when that match is not
unique it prints ``?``. The stored complexity is computed before the overwrite, so it is unaffected.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from scripts.report_game import fetch_frames
from scripts.run_smoke_game import _physical_resource_id

REPORTED_COMPLEXITIES = ("MEDIUM", "HIGH")

_MOVEMENT_TYPES = frozenset({"HOLD", "MOVE", "SUPPORT", "CONVOY_MOVE", "CONVOY_TRANSPORT"})
_MOVER_TYPES = frozenset({"MOVE", "CONVOY_MOVE"})
_TRANSPORT_TYPES = frozenset({"SUPPORT", "CONVOY_TRANSPORT"})
_STAMPED_SOURCES = frozenset({"AGENT", "SYSTEM_DEFAULT"})
_COLUMNS = (
    "Phase",
    "Power",
    "Unit type",
    "Unit location",
    "Order type",
    "Source",
    "Destination",
    "Complexity",
)


@dataclass(frozen=True)
class MoveRow:
    phase: str
    power: str
    unit_type: str
    unit_location: str
    order_type: str
    source: str
    destination: str
    complexity: str


def _unit_types(board: Mapping[str, Any]) -> dict[tuple[str, str], str]:
    return {
        (str(unit["power"]), str(unit["location"])): str(unit["type"])
        for unit in board.get("units") or []
    }


def _record_unit_type(
    record: Mapping[str, Any], power: str, location: str, board: Mapping[tuple[str, str], str]
) -> str:
    """The engine-stamped ``unitType`` when present, else the pre-move board's, else ``?``."""
    if "attributedTo" in record and record.get("unitType"):
        return str(record["unitType"])
    return board.get((power, location), "?")


def _source_territory(record: Mapping[str, Any], records: Sequence[Mapping[str, Any]]) -> str:
    """The supported or convoyed territory of a SUPPORT / CONVOY_TRANSPORT record, else empty."""
    if record.get("type") not in _TRANSPORT_TYPES:
        return ""
    stored = record.get("source")
    if stored is not None and stored not in _STAMPED_SOURCES:
        return str(stored)
    destination = record.get("destination")
    movers = {
        mover.get("location")
        for mover in records
        if mover.get("type") in _MOVER_TYPES and mover.get("destination") == destination
    }
    movers.discard(None)
    return str(movers.pop()) if len(movers) == 1 else "?"


def extract_complex_moves(frames: Sequence[Mapping[str, Any]]) -> tuple[list[MoveRow], int]:
    """Return the MEDIUM/HIGH movement rows, and the count of movement records lacking a grade.

    The second value is non-zero only for games adjudicated before complexity was recorded.
    """
    rows: list[MoveRow] = []
    ungraded = 0
    unit_types: dict[tuple[str, str], str] = {}
    for frame in frames:
        if frame.get("type") == "BOARD_STATE":
            unit_types = _unit_types(frame.get("payload") or {})
            continue
        if frame.get("type") != "RESOLUTION":
            continue
        records = frame.get("payload") or []
        phase = str(frame.get("phase", ""))
        for record in records:
            if record.get("type") not in _MOVEMENT_TYPES:
                continue
            complexity = record.get("complexity")
            if complexity is None:
                ungraded += 1
                continue
            if complexity not in REPORTED_COMPLEXITIES:
                continue
            power = str(record.get("power", ""))
            location = str(record["location"])
            rows.append(
                MoveRow(
                    phase=phase,
                    power=power,
                    unit_type=_record_unit_type(record, power, location, unit_types),
                    unit_location=location,
                    order_type=str(record["type"]),
                    source=_source_territory(record, records),
                    destination=str(record.get("destination") or ""),
                    complexity=complexity,
                )
            )
    return rows, ungraded


def format_table(rows: Sequence[MoveRow]) -> str:
    lines = [
        "| " + " | ".join(_COLUMNS) + " |",
        "|" + "|".join("---" for _ in _COLUMNS) + "|",
    ]
    for row in rows:
        cells = (
            row.phase,
            row.power,
            row.unit_type,
            row.unit_location,
            row.order_type,
            row.source,
            row.destination,
            row.complexity,
        )
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", default="dev", choices=["dev", "demo"])
    parser.add_argument("--region", default="eu-central-1")
    parser.add_argument("--game-id", required=True)
    args = parser.parse_args()

    frames_table_name = _physical_resource_id(
        f"AiDiplomacy-Data-{args.stage}", "Frames", "AWS::DynamoDB::Table", args.region
    )
    frames = fetch_frames(frames_table_name, args.game_id)
    rows, ungraded = extract_complex_moves(frames)

    if rows:
        print(format_table(rows))
    else:
        print("No MEDIUM or HIGH complexity moves found.")
    medium = sum(1 for row in rows if row.complexity == "MEDIUM")
    high = sum(1 for row in rows if row.complexity == "HIGH")
    print(f"\nGame {args.game_id}: {medium} MEDIUM, {high} HIGH")
    if ungraded:
        print(f"Note: {ungraded} movement order(s) predate complexity grading and were skipped.")


if __name__ == "__main__":
    main()
