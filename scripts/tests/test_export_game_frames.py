import json
from decimal import Decimal
from pathlib import Path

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
