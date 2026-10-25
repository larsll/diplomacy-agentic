import json
from pathlib import Path

from scripts.prune_cdk_out import main, prune


def _write(path: Path, content: object) -> None:
    path.write_text(json.dumps(content), encoding="utf-8")


def _asset(outdir: Path, name: str, size: int = 10) -> Path:
    directory = outdir / f"asset.{name}"
    directory.mkdir()
    (directory / "payload").write_bytes(b"x" * size)
    return directory


def _assembly(outdir: Path, *, file_asset: str, image_asset: str) -> None:
    """A root assembly with one nested stage assembly, like AiDiplomacyStage produces."""
    _write(
        outdir / "manifest.json",
        {"artifacts": {"dev": {"type": "cdk:cloud-assembly", "properties": {"directoryName": "assembly-dev"}}}},
    )
    nested = outdir / "assembly-dev"
    nested.mkdir()
    _write(
        nested / "manifest.json",
        {
            "artifacts": {
                "Stack.assets": {"type": "cdk:asset-manifest", "properties": {"file": "Stack.assets.json"}},
                "Stack": {"type": "aws:cloudformation:stack", "properties": {}},
            }
        },
    )
    _write(
        nested / "Stack.assets.json",
        {
            "files": {
                "a": {"source": {"path": f"../asset.{file_asset}", "packaging": "zip"}},
                "t": {"source": {"path": "Stack.template.json", "packaging": "file"}},
            },
            "dockerImages": {"i": {"source": {"directory": f"../asset.{image_asset}"}}},
        },
    )


def test_prune_removes_only_unreferenced_assets(tmp_path: Path) -> None:
    _assembly(tmp_path, file_asset="live1", image_asset="live2")
    live1, live2 = _asset(tmp_path, "live1"), _asset(tmp_path, "live2")
    stale, stale_building = _asset(tmp_path, "stale", 100), _asset(tmp_path, "live1-building", 50)
    (tmp_path / "tree.json").write_text("{}", encoding="utf-8")

    removed, freed = prune(tmp_path)

    assert (removed, freed) == (2, 150)
    assert live1.exists() and live2.exists()
    assert not stale.exists() and not stale_building.exists()
    assert (tmp_path / "tree.json").exists() and (tmp_path / "assembly-dev").exists()


def test_dry_run_reports_without_deleting(tmp_path: Path) -> None:
    _assembly(tmp_path, file_asset="live1", image_asset="live2")
    stale = _asset(tmp_path, "stale", 100)

    assert prune(tmp_path, dry_run=True) == (1, 100)
    assert stale.exists()


def test_main_without_assembly_does_nothing(tmp_path: Path) -> None:
    stale = _asset(tmp_path, "stale")

    assert main([str(tmp_path)]) == 0
    assert stale.exists()


def test_main_deletes_nothing_when_a_manifest_is_unreadable(tmp_path: Path) -> None:
    _assembly(tmp_path, file_asset="live1", image_asset="live2")
    (tmp_path / "assembly-dev" / "Stack.assets.json").write_text("{not json", encoding="utf-8")
    stale = _asset(tmp_path, "stale")

    assert main([str(tmp_path)]) == 1
    assert stale.exists()
