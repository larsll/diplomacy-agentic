"""Tests for the one-time backfill scripts; both write to live tables, so run them on moto."""

from collections.abc import Callable
from typing import Any

import pytest

from scripts import backfill_games_record_type, backfill_games_stats


def _run(
    module: Any,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    *args: str,
) -> str:
    monkeypatch.setattr("sys.argv", [module.__name__, "--stage", "test", *args])
    module.main()
    return capsys.readouterr().out


def _meta(game_id: str, **attributes: Any) -> dict[str, Any]:
    return {"PK": f"GAME#{game_id}", "SK": "META", **attributes}


def _frame(game_id: str, number: int, frame_type: str, **attributes: Any) -> dict[str, Any]:
    return {
        "PK": f"GAME#{game_id}",
        "SK": f"FRAME#{number:05d}",
        "type": frame_type,
        "phase": "1901-SPRING-MOVEMENT",
        "timestamp": f"2026-01-01T00:00:{number:02d}Z",
        "payload": {},
        **attributes,
    }


def _item(table: Any, game_id: str) -> dict[str, Any]:
    item: dict[str, Any] = table.get_item(Key={"PK": f"GAME#{game_id}", "SK": "META"})["Item"]
    return item


def test_record_type_backfill_stamps_only_meta_items_missing_the_attribute(
    data_tables: tuple[Any, Any],
    stack_lookup: Callable[..., None],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    games, _ = data_tables
    stack_lookup("scripts.backfill_games_record_type")
    games.put_item(Item=_meta("old", status="COMPLETED"))
    games.put_item(Item=_meta("stamped", recordType="ARCHIVED"))
    games.put_item(Item={"PK": "GAME#old", "SK": "CONFIG", "note": "not a META item"})

    output = _run(backfill_games_record_type, monkeypatch, capsys)

    assert "Updated 1 game(s) in games" in output
    assert _item(games, "old")["recordType"] == "GAME"
    assert _item(games, "old")["status"] == "COMPLETED"
    assert _item(games, "stamped")["recordType"] == "ARCHIVED"
    config = games.get_item(Key={"PK": "GAME#old", "SK": "CONFIG"})["Item"]
    assert "recordType" not in config


def test_record_type_backfill_dry_run_writes_nothing(
    data_tables: tuple[Any, Any],
    stack_lookup: Callable[..., None],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    games, _ = data_tables
    stack_lookup("scripts.backfill_games_record_type")
    games.put_item(Item=_meta("old"))

    output = _run(backfill_games_record_type, monkeypatch, capsys, "--dry-run")

    assert "Would update 1 game(s)" in output
    assert "recordType" not in _item(games, "old")


def test_record_type_backfill_follows_scan_pagination(
    data_tables: tuple[Any, Any],
    stack_lookup: Callable[..., None],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    games, _ = data_tables
    stack_lookup("scripts.backfill_games_record_type")
    padding = "x" * 350_000  # a scan page is capped at 1 MB, so five items span several pages
    for number in range(5):
        games.put_item(Item=_meta(f"g{number}", padding=padding))

    output = _run(backfill_games_record_type, monkeypatch, capsys)

    assert "Updated 5 game(s)" in output
    assert all(_item(games, f"g{number}")["recordType"] == "GAME" for number in range(5))


@pytest.fixture
def stats_tables(
    data_tables: tuple[Any, Any], stack_lookup: Callable[..., None]
) -> tuple[Any, Any]:
    games, frames = data_tables
    stack_lookup("scripts.backfill_games_stats")
    games.put_item(Item=_meta("done", status="COMPLETED"))
    games.put_item(Item=_meta("has-stats", status="COMPLETED", stats={"frameCount": 99}))
    games.put_item(Item=_meta("running", status="RUNNING"))
    games.put_item(Item=_meta("empty", status="FAILED"))
    for game_id in ("done", "has-stats", "running"):
        frames.put_item(Item=_frame(game_id, 1, "MESSAGE"))
        frames.put_item(
            Item=_frame(
                game_id,
                2,
                "GAME_END",
                payload={"reason": "SOLO_VICTORY", "winners": ["FRANCE"]},
            )
        )
    return games, frames


def test_stats_backfill_writes_only_missing_stats_on_terminal_games(
    stats_tables: tuple[Any, Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    games, _ = stats_tables

    output = _run(backfill_games_stats, monkeypatch, capsys)

    assert "Updated 1 game(s); 1 had no frames to summarize" in output
    assert _item(games, "done")["stats"] == {
        "frameCount": 2,
        "turnCount": 1,
        "endReason": "SOLO_VICTORY",
        "endedAt": "2026-01-01T00:00:02Z",
        "winners": ["FRANCE"],
    }
    assert _item(games, "has-stats")["stats"] == {"frameCount": 99}
    assert "stats" not in _item(games, "running")
    assert "stats" not in _item(games, "empty")


def test_stats_backfill_force_overwrites_an_existing_block(
    stats_tables: tuple[Any, Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    games, _ = stats_tables

    output = _run(backfill_games_stats, monkeypatch, capsys, "--force")

    assert "Updated 2 game(s)" in output
    assert _item(games, "has-stats")["stats"]["frameCount"] == 2
    assert "stats" not in _item(games, "running")


def test_stats_backfill_force_keeps_a_recorded_reason_the_frames_cannot_derive(
    stats_tables: tuple[Any, Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    games, frames = stats_tables
    games.put_item(
        Item=_meta(
            "immobilized",
            status="ABORTED",
            stats={"frameCount": 99, "endReason": "IMMOBILIZED_POWER"},
        )
    )
    games.put_item(
        Item=_meta("hung", status="ABORTED", stats={"frameCount": 1, "endReason": "HUNG"})
    )
    for game_id in ("immobilized", "hung"):
        frames.put_item(Item=_frame(game_id, 1, "MESSAGE"))

    _run(backfill_games_stats, monkeypatch, capsys, "--force")

    assert _item(games, "immobilized")["stats"]["endReason"] == "IMMOBILIZED_POWER"
    assert _item(games, "immobilized")["stats"]["frameCount"] == 1
    # A HUNG placeholder is not a real reason; it is replaced by the terminal status.
    assert _item(games, "hung")["stats"]["endReason"] == "ABORTED"
    # A natural GAME_END reason still wins over the status.
    assert _item(games, "done")["stats"]["endReason"] == "SOLO_VICTORY"


def test_stats_backfill_game_id_limits_the_run_to_one_game(
    stats_tables: tuple[Any, Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    games, frames = stats_tables
    games.put_item(Item=_meta("other", status="COMPLETED"))
    frames.put_item(Item=_frame("other", 1, "MESSAGE"))

    output = _run(backfill_games_stats, monkeypatch, capsys, "--game-id", "done")

    assert "Updated 1 game(s); 0 had no frames" in output
    assert "stats" in _item(games, "done")
    assert "stats" not in _item(games, "other")


def test_stats_backfill_follows_scan_pagination(
    stats_tables: tuple[Any, Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    games, _ = stats_tables
    padding = "x" * 350_000  # a scan page is capped at 1 MB, so these items span several pages
    for number in range(5):
        games.put_item(Item=_meta(f"padded{number}", status="ABORTED", padding=padding))

    output = _run(backfill_games_stats, monkeypatch, capsys)

    # Every padded game is reached (none has frames), plus "empty" and the one real backfill.
    assert "Updated 1 game(s); 6 had no frames to summarize" in output


def test_stats_backfill_dry_run_reports_without_writing(
    stats_tables: tuple[Any, Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    games, _ = stats_tables

    output = _run(backfill_games_stats, monkeypatch, capsys, "--dry-run", "--force")

    assert "Would finalize done:" in output
    assert "Would update 2 game(s)" in output
    assert "stats" not in _item(games, "done")
    assert _item(games, "has-stats")["stats"] == {"frameCount": 99}
