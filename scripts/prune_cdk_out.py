"""Delete stale asset directories from a CDK cloud-assembly output directory.

Usage: python3 -m scripts.prune_cdk_out [CDK_OUT] [--dry-run]   (default: cdk/cdk.out)

CDK stages every changed asset into `cdk.out/asset.<hash>` and never removes old ones, so the
directory grows by tens of MB per source change. CDK hashes every file under the output directory
on each synth (cdk-nag runs as a validation plugin, see aws/aws-cdk#38614), so a bloated `cdk.out`
makes every synth slower. Run this after a successful synth/diff/deploy: the manifests then
describe exactly the assets that are current, and the bundling cache for those is kept.

Nothing is deleted unless every manifest can be read.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any

ASSET_PREFIX = "asset."
DEFAULT_OUTDIR = Path("cdk/cdk.out")


def _load_json(path: Path) -> dict[str, Any]:
    loaded = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError(f"{path} is not a JSON object")
    return loaded


def _referenced_assets(assembly: Path, found: set[Path]) -> None:
    """Add every asset path referenced by `assembly` and its nested assemblies to `found`."""
    manifest = _load_json(assembly / "manifest.json")
    for artifact in manifest.get("artifacts", {}).values():
        properties = artifact.get("properties", {})
        if artifact.get("type") == "cdk:cloud-assembly":
            _referenced_assets(assembly / properties["directoryName"], found)
        elif artifact.get("type") == "cdk:asset-manifest":
            assets = _load_json(assembly / properties["file"])
            for entry in (
                *assets.get("files", {}).values(),
                *assets.get("dockerImages", {}).values(),
            ):
                source = entry.get("source", {})
                location = source.get("path") or source.get("directory")
                if location:
                    found.add((assembly / location).resolve())


def _size_bytes(path: Path) -> int:
    if path.is_symlink() or path.is_file():
        return path.lstat().st_size
    return sum(item.lstat().st_size for item in path.rglob("*") if not item.is_dir())


def prune(outdir: Path, *, dry_run: bool = False) -> tuple[int, int]:
    """Remove unreferenced `asset.*` entries; return (entries removed, bytes freed)."""
    referenced: set[Path] = set()
    _referenced_assets(outdir, referenced)
    removed = freed = 0
    for entry in sorted(outdir.iterdir()):
        if not entry.name.startswith(ASSET_PREFIX) or entry.resolve() in referenced:
            continue
        freed += _size_bytes(entry)
        removed += 1
        if dry_run:
            continue
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()
    return removed, freed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("outdir", nargs="?", type=Path, default=DEFAULT_OUTDIR)
    parser.add_argument("--dry-run", action="store_true", help="report what would be removed")
    args = parser.parse_args(argv)
    if not (args.outdir / "manifest.json").is_file():
        print(f"{args.outdir}: no cloud assembly found, nothing to prune")
        return 0
    try:
        removed, freed = prune(args.outdir, dry_run=args.dry_run)
    except (OSError, ValueError, KeyError) as error:
        print(f"{args.outdir}: could not read the cloud assembly, pruned nothing: {error}")
        return 1
    verb = "would remove" if args.dry_run else "removed"
    print(f"{args.outdir}: {verb} {removed} stale asset(s), {freed / 1_000_000:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
