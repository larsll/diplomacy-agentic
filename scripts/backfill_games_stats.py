"""One-time backfill: (re)compute `stats` for terminal games.

Two independent bugs left every game's `stats` block wrong or missing:
- `get_game.py` used to write a reconciled terminal status directly without ever calling
  `finalize_game` (fixed alongside this script), so a game opened (Replay view) right as it
  finished got stuck at a terminal status with no `stats` block forever — `reconcile_status` only
  re-checks Step Functions while the stored status is still `RUNNING`.
- `compute_stats`'s `turnCount` checked for a phase name ending in "NEGOTIATION", which never
  occurs — negotiation frames carry the season's movement phase instead (fixed in
  `game_finalizer.py`), so every previously-written `stats.turnCount` is `0`.

Usage: PYTHONPATH=lib python -m scripts.backfill_games_stats --stage dev [--game-id ID]
                                                               [--force] [--dry-run]

`--force` recomputes and overwrites `stats` even for games that already have a (wrong) block;
without it, only games missing `stats` entirely are touched.

(`PYTHONPATH=lib` is needed because agents/api/config live under `lib/` — see pyproject.toml.)
"""

from __future__ import annotations

import argparse
import os

import boto3

from scripts.run_smoke_game import _physical_resource_id

_REGION = "eu-central-1"
_TERMINAL_STATUSES = {"COMPLETED", "FAILED", "ABORTED", "BUDGET_STOPPED", "HUNG"}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", required=True)
    parser.add_argument("--game-id", help="only backfill this one game")
    parser.add_argument(
        "--force", action="store_true", help="recompute even if stats already exist"
    )
    parser.add_argument("--dry-run", action="store_true", help="report without writing")
    args = parser.parse_args()

    stack_name = f"AiDiplomacy-Data-{args.stage}"
    games_table_name = _physical_resource_id(stack_name, "Games", "AWS::DynamoDB::Table", _REGION)
    frames_table_name = _physical_resource_id(stack_name, "Frames", "AWS::DynamoDB::Table", _REGION)
    # game_finalizer reads these from the environment, same as the Lambda handlers do.
    os.environ["GAMES_TABLE_NAME"] = games_table_name
    os.environ["FRAMES_TABLE_NAME"] = frames_table_name

    from orchestration.game_finalizer import compute_stats

    table = boto3.resource("dynamodb", region_name=_REGION).Table(games_table_name)

    candidates: list[dict[str, object]] = []
    if args.game_id:
        item = table.get_item(Key={"PK": f"GAME#{args.game_id}", "SK": "META"}).get("Item")
        if item is not None:
            candidates.append(item)
    else:
        scan_kwargs: dict[str, object] = {}
        while True:
            result = table.scan(**scan_kwargs)
            candidates.extend(result["Items"])
            if "LastEvaluatedKey" not in result:
                break
            scan_kwargs["ExclusiveStartKey"] = result["LastEvaluatedKey"]

    updated = 0
    skipped = 0
    for item in candidates:
        if item.get("SK") != "META" or ("stats" in item and not args.force):
            continue
        status = item.get("status")
        if not isinstance(status, str) or status not in _TERMINAL_STATUSES:
            continue
        game_id = str(item["PK"]).removeprefix("GAME#")
        stats = compute_stats(game_id, end_reason=status)
        if not stats:
            skipped += 1
            continue
        # A reason the frames cannot give back (e.g. IMMOBILIZED_POWER on an ABORTED game) falls
        # back to the status above; --force must not overwrite the recorded one with it.
        existing = item.get("stats")
        recorded = existing.get("endReason") if isinstance(existing, dict) else None
        if stats["endReason"] == status and isinstance(recorded, str) and recorded != "HUNG":
            stats["endReason"] = recorded
        updated += 1
        verb = "Would finalize" if args.dry_run else "Finalizing"
        print(f"{verb} {game_id}: {stats}")
        if not args.dry_run:
            # write directly (not via finalize_game): --force must overwrite an existing block,
            # which finalize_game's attribute_not_exists(stats) guard would otherwise reject.
            table.update_item(
                Key={"PK": item["PK"], "SK": "META"},
                UpdateExpression="SET stats = :stats",
                ExpressionAttributeValues={":stats": stats},
            )

    verb = "Would update" if args.dry_run else "Updated"
    print(f"{verb} {updated} game(s); {skipped} had no frames to summarize")


if __name__ == "__main__":
    main()
