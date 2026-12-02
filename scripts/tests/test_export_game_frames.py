import importlib
import json
from decimal import Decimal
from pathlib import Path

import pytest

from scripts.export_game_frames import write_frames


def test_write_frames_serialises_dynamodb_decimals(tmp_path: Path) -> None:
    output = tmp_path / "frames.json"

    write_frames(
        [{"SK": "FRAME#00001", "type": "BOARD_STATE", "payload": {"count": Decimal("3"), "spend": Decimal("1.5")}}],
        output,
    )

    frames = json.loads(output.read_text(encoding="utf-8"))
    assert frames[0]["payload"] == {"count": 3, "spend": 1.5}
    assert isinstance(frames[0]["payload"]["count"], int)


@pytest.mark.parametrize("module", ["export_game_frames", "game_complexity_report"])
def test_cli_scripts_read_frames_in_the_requested_region(
    module: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    script = importlib.import_module(f"scripts.{module}")
    regions: list[str | None] = []
    monkeypatch.setattr(script, "_physical_resource_id", lambda *_args: "FramesTable")
    monkeypatch.setattr(
        script, "fetch_frames", lambda _table, _game, region=None: regions.append(region) or []
    )
    monkeypatch.setattr("sys.argv", [module, "--game-id", "g1", "--region", "eu-west-1"])
    monkeypatch.chdir(tmp_path)  # export_game_frames writes frames.json to the working directory

    script.main()

    assert regions == ["eu-west-1"]
