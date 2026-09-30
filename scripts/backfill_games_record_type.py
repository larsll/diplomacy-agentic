"""One-time backfill: stamp existing Games META items with ``recordType = "GAME"``.

``list_games.py`` queries the ``ByCreatedAt`` GSI (partition key ``recordType``), which only
includes items that have that attribute set. Games created before that GSI existed won't appear
in listings until this backfill runs once against a deployed stage's Games table.

Usage: PYTHONPATH=lib python -m scripts.backfill_games_record_type --stage dev [--dry-run]

(`PYTHONPATH=lib` is needed because agents/api/config live under `lib/` — see pyproject.toml.)
"""

from __future__ import annotations

import argparse

import boto3

from scripts.run_smoke_game import _physical_resource_id

_REGION = "eu-central-1"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", required=True, choices=["dev", "demo"])
    parser.add_argument("--dry-run", action="store_true", help="report without writing")
    args = parser.parse_args()

    stack_name = f"AiDiplomacy-Data-{args.stage}"
    table_name = _physical_resource_id(stack_name, "Games", "AWS::DynamoDB::Table", _REGION)
    table = boto3.resource("dynamodb", region_name=_REGION).Table(table_name)

    updated = 0
    scan_kwargs: dict[str, object] = {}
    while True:
        result = table.scan(**scan_kwargs)
        for item in result["Items"]:
            if item.get("SK") != "META" or "recordType" in item:
                continue
            updated += 1
            if args.dry_run:
                continue
            table.update_item(
                Key={"PK": item["PK"], "SK": item["SK"]},
                UpdateExpression="SET recordType = :t",
                ExpressionAttributeValues={":t": "GAME"},
            )
        if "LastEvaluatedKey" not in result:
            break
        scan_kwargs["ExclusiveStartKey"] = result["LastEvaluatedKey"]

    verb = "Would update" if args.dry_run else "Updated"
    print(f"{verb} {updated} game(s) in {table_name}")


if __name__ == "__main__":
    main()
