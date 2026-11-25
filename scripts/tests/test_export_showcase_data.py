import json
from pathlib import Path

from scripts.export_showcase_data import export, frame_list, game_detail

META = {
    "status": "COMPLETED",
    "createdAt": "2026-11-07T18:06:01+00:00",
    "totalSpendUsd": 1.5,
    "resolvedConfig": {
        "powers": {
            "ITALY": {"provider": "bedrock-runtime", "modelId": "global.anthropic.claude-opus-5-5"}
        }
    },
    "stats": {"endReason": "TURN_LIMIT", "turnCount": 30, "winners": ["ITALY"], "endedAt": "x"},
    "spendBreakdownJson": '{"total": {"costUsd": 1.5}}',
}


def test_game_detail_publishes_no_creator_identity() -> None:
    detail = game_detail("g1", {**META, "createdBy": "someone@example.com"})

    assert detail["createdBy"] == ""
    assert detail["spendBreakdown"] == {"total": {"costUsd": 1.5}}


def test_frame_list_orders_by_sequence_and_drops_keys() -> None:
    frames = frame_list(
        [
            {
                "PK": "GAME#g1",
                "SK": "FRAME#00002",
                "type": "B",
                "phase": "p",
                "timestamp": "t",
                "payload": {},
            },
            {
                "PK": "GAME#g1",
                "SK": "FRAME#00001",
                "type": "A",
                "phase": "p",
                "timestamp": "t",
                "payload": {},
            },
        ]
    )

    assert [frame["sequence"] for frame in frames] == ["00001", "00002"]
    assert "PK" not in frames[0]


def test_export_writes_index_game_frames_and_config(tmp_path: Path) -> None:
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    frame = {"SK": "FRAME#00001", "type": "A", "phase": "p", "timestamp": "t", "payload": {}}
    (raw_dir / "game2-g1.json").write_text(
        json.dumps({"gameId": "g1", "meta": META, "frames": [frame]})
    )
    output = tmp_path / "data"

    entries = export(raw_dir, output)

    assert entries[0]["models"] == {"ITALY": "Claude Opus 5.5"}
    assert entries[0]["number"] == 2
    assert (
        json.loads((output / "games" / "g1" / "frames.json").read_text())["frames"][0]["sequence"]
        == "00001"
    )
    assert json.loads((output / "index.json").read_text())["games"][0]["winners"] == ["ITALY"]
    assert "modelCatalog" in json.loads((output / "config.json").read_text())
