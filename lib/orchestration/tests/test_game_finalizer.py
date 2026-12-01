from typing import Any

import boto3
import pytest
from moto import mock_aws

from orchestration.game_finalizer import (
    compute_stats,
    finalize_game,
    is_running,
    latest_activity_iso,
    write_terminal_frame,
)


def _frames_table(dynamodb: Any) -> Any:
    return dynamodb.create_table(
        TableName="frames",
        KeySchema=[
            {"AttributeName": "PK", "KeyType": "HASH"},
            {"AttributeName": "SK", "KeyType": "RANGE"},
        ],
        AttributeDefinitions=[
            {"AttributeName": "PK", "AttributeType": "S"},
            {"AttributeName": "SK", "AttributeType": "S"},
        ],
        BillingMode="PAY_PER_REQUEST",
    )


def _games_table(dynamodb: Any) -> Any:
    return dynamodb.create_table(
        TableName="games",
        KeySchema=[
            {"AttributeName": "PK", "KeyType": "HASH"},
            {"AttributeName": "SK", "KeyType": "RANGE"},
        ],
        AttributeDefinitions=[
            {"AttributeName": "PK", "AttributeType": "S"},
            {"AttributeName": "SK", "AttributeType": "S"},
        ],
        BillingMode="PAY_PER_REQUEST",
    )


@mock_aws
def test_compute_stats_counts_phases_with_negotiation_activity(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    frames = _frames_table(dynamodb)
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    # Negotiation frames carry the season's movement phase, not a phase of their own.
    for sequence, frame_type, phase in (
        ("00001", "MESSAGE", "1901-SPRING-MOVEMENT"),
        ("00002", "NEGOTIATION_READY", "1901-SPRING-MOVEMENT"),
        ("00003", "ORDER_SUBMITTED", "1901-SPRING-MOVEMENT"),
        ("00004", "RESOLUTION", "1901-SPRING-MOVEMENT"),
        ("00005", "MESSAGE", "1901-FALL-MOVEMENT"),
        ("00006", "ORDER_SUBMITTED", "1901-FALL-MOVEMENT"),
        ("00007", "GAME_END", "1901-FALL-MOVEMENT"),
    ):
        frames.put_item(
            Item={
                "PK": "GAME#abc",
                "SK": f"FRAME#{sequence}",
                "type": frame_type,
                "phase": phase,
                "timestamp": f"2026-01-01T00:00:0{sequence[-1]}+00:00",
                "payload": {"reason": "SOLO_VICTORY", "winners": ["FRANCE"]}
                if frame_type == "GAME_END"
                else {},
            }
        )

    stats = compute_stats("abc", end_reason="COMPLETED")

    assert stats["frameCount"] == 7
    assert stats["turnCount"] == 2
    assert stats["endReason"] == "SOLO_VICTORY"
    assert stats["winners"] == ["FRANCE"]


@mock_aws
def test_compute_stats_falls_back_to_status_when_no_game_end_frame(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    frames = _frames_table(dynamodb)
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    frames.put_item(
        Item={
            "PK": "GAME#abc",
            "SK": "FRAME#00001",
            "type": "BUDGET_STOPPED",
            "phase": "1901-SPRING-MOVEMENT",
            "timestamp": "2026-01-01T00:00:00+00:00",
            "payload": {},
        }
    )

    stats = compute_stats("abc", end_reason="BUDGET_STOPPED")

    assert stats["endReason"] == "BUDGET_STOPPED"
    assert "winners" not in stats


@mock_aws
def test_compute_stats_ends_at_the_latest_timestamp_whatever_the_frame_order(
    monkeypatch: Any,
) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    frames = _frames_table(dynamodb)
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    for sequence, timestamp in (
        ("00001", "2026-01-01T00:00:05+00:00"),
        ("00002", "2026-01-01T00:00:09+00:00"),
        ("00003", "2026-01-01T00:00:02+00:00"),
    ):
        frames.put_item(
            Item={
                "PK": "GAME#abc",
                "SK": f"FRAME#{sequence}",
                "type": "ORDER_SUBMITTED",
                "phase": "1901-SPRING-MOVEMENT",
                "timestamp": timestamp,
                "payload": {},
            }
        )

    assert compute_stats("abc", end_reason="ABORTED")["endedAt"] == "2026-01-01T00:00:09+00:00"


@mock_aws
@pytest.mark.parametrize(
    "payload", [{}, {"reason": "", "winners": []}, {"reason": None, "winners": "FRANCE"}]
)
def test_compute_stats_ignores_a_game_end_frame_without_a_usable_reason_or_winners(
    monkeypatch: Any, payload: dict[str, Any]
) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    frames = _frames_table(dynamodb)
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    frames.put_item(
        Item={
            "PK": "GAME#abc",
            "SK": "FRAME#00001",
            "type": "GAME_END",
            "phase": "1901-SPRING-MOVEMENT",
            "timestamp": "2026-01-01T00:00:00+00:00",
            "payload": payload,
        }
    )

    stats = compute_stats("abc", end_reason="COMPLETED")

    assert stats["endReason"] == "COMPLETED"
    assert "winners" not in stats


def _put_frame(frames: Any, sequence: str, timestamp: str) -> None:
    frames.put_item(
        Item={
            "PK": "GAME#abc",
            "SK": f"FRAME#{sequence}",
            "type": "ORDER_SUBMITTED",
            "phase": "1901-SPRING-MOVEMENT",
            "timestamp": timestamp,
            "payload": {},
        }
    )


@mock_aws
@pytest.mark.parametrize(
    ("created_at", "frame_timestamps", "expected"),
    [
        ("2026-01-01T00:00:00+00:00", [], "2026-01-01T00:00:00+00:00"),
        (
            "2026-01-01T00:00:00+00:00",
            ["2026-01-01T00:05:00+00:00", "2026-01-01T00:03:00+00:00"],
            "2026-01-01T00:05:00+00:00",
        ),
        ("2026-01-01T01:00:00+00:00", ["2026-01-01T00:05:00+00:00"], "2026-01-01T01:00:00+00:00"),
        (None, ["2026-01-01T00:05:00+00:00"], "2026-01-01T00:05:00+00:00"),
        (None, [], None),
    ],
    ids=["no-frames", "latest-frame", "created-after-frames", "no-created-at", "nothing"],
)
def test_latest_activity_is_the_newest_of_creation_and_frames(
    monkeypatch: Any, created_at: str | None, frame_timestamps: list[str], expected: str | None
) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    games = _games_table(dynamodb)
    frames = _frames_table(dynamodb)
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    games.put_item(
        Item={"PK": "GAME#abc", "SK": "META", **({"createdAt": created_at} if created_at else {})}
    )
    for index, timestamp in enumerate(frame_timestamps, start=1):
        _put_frame(frames, f"{index:05d}", timestamp)

    assert latest_activity_iso("abc") == expected


@mock_aws
def test_finalize_game_writes_status_and_stats_once(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    games = _games_table(dynamodb)
    frames = _frames_table(dynamodb)
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    games.put_item(Item={"PK": "GAME#abc", "SK": "META", "status": "RUNNING"})
    _put_frame(frames, "00001", "2026-01-01T00:00:00+00:00")

    finalize_game("abc", "ABORTED")

    stored = games.get_item(Key={"PK": "GAME#abc", "SK": "META"})["Item"]
    assert stored["status"] == "ABORTED"
    assert stored["stats"]["endReason"] == "ABORTED"
    assert stored["stats"]["endedAt"] == "2026-01-01T00:00:00+00:00"


@mock_aws
def test_compute_stats_returns_empty_when_no_frames(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    _frames_table(dynamodb)
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")

    assert compute_stats("missing", end_reason="COMPLETED") == {}


@mock_aws
def test_finalize_game_never_clobbers_existing_stats(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    games = _games_table(dynamodb)
    frames = _frames_table(dynamodb)
    games.put_item(
        Item={
            "PK": "GAME#abc",
            "SK": "META",
            "status": "COMPLETED",
            "stats": {"frameCount": 1, "turnCount": 0, "endReason": "COMPLETED"},
        }
    )
    frames.put_item(
        Item={
            "PK": "GAME#abc",
            "SK": "FRAME#00001",
            "type": "MESSAGE",
            "phase": "1901-SPRING-MOVEMENT",
            "timestamp": "2026-01-01T00:00:00+00:00",
        }
    )
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")

    finalize_game("abc", "COMPLETED")

    stored = games.get_item(Key={"PK": "GAME#abc", "SK": "META"})["Item"]
    assert stored["stats"]["turnCount"] == 0


@mock_aws
def test_finalize_game_records_a_custom_end_reason(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    games = _games_table(dynamodb)
    frames = _frames_table(dynamodb)
    games.put_item(Item={"PK": "GAME#abc", "SK": "META", "status": "RUNNING"})
    frames.put_item(
        Item={
            "PK": "GAME#abc",
            "SK": "FRAME#00001",
            "type": "GAME_ABORTED",
            "phase": "1901-SPRING-MOVEMENT",
            "timestamp": "2026-01-01T00:00:00+00:00",
        }
    )
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")

    finalize_game("abc", "ABORTED", end_reason="IMMOBILIZED_POWER")

    stored = games.get_item(Key={"PK": "GAME#abc", "SK": "META"})["Item"]
    assert stored["stats"]["endReason"] == "IMMOBILIZED_POWER"


@mock_aws
def test_finalize_game_does_nothing_for_a_missing_game(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    games = _games_table(dynamodb)
    _frames_table(dynamodb)
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")

    assert finalize_game("gone", "COMPLETED") is False
    assert games.scan()["Items"] == []


@mock_aws
@pytest.mark.parametrize("stored", ["ABORTED", "BUDGET_STOPPED", "FAILED", "COMPLETED"])
def test_finalize_game_never_overwrites_a_terminal_status(monkeypatch: Any, stored: str) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    games = _games_table(dynamodb)
    _frames_table(dynamodb)
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    games.put_item(Item={"PK": "GAME#abc", "SK": "META", "status": stored})

    assert finalize_game("abc", "COMPLETED") is False

    item = games.get_item(Key={"PK": "GAME#abc", "SK": "META"})["Item"]
    assert item["status"] == stored
    assert "stats" not in item


@mock_aws
def test_finalize_game_upgrades_a_legacy_hung_record(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    games = _games_table(dynamodb)
    _put_frame(_frames_table(dynamodb), "00001", "2026-01-01T00:00:00+00:00")
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    games.put_item(
        Item={
            "PK": "GAME#abc",
            "SK": "META",
            "status": "HUNG",
            "stats": {"frameCount": 1, "endReason": "HUNG"},
        }
    )

    assert finalize_game("abc", "COMPLETED") is True

    item = games.get_item(Key={"PK": "GAME#abc", "SK": "META"})["Item"]
    assert (item["status"], item["stats"]["endReason"]) == ("COMPLETED", "COMPLETED")


@mock_aws
def test_is_running_covers_running_and_hung_games_only(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    games = _games_table(dynamodb)
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    for game_id, status in (("a", "RUNNING"), ("b", "HUNG"), ("c", "ABORTED")):
        games.put_item(Item={"PK": f"GAME#{game_id}", "SK": "META", "status": status})

    assert [is_running(game_id) for game_id in ("a", "b", "c", "missing")] == [
        True,
        True,
        False,
        False,
    ]


@mock_aws
def test_write_terminal_frame_is_idempotent_per_frame_type(monkeypatch: Any) -> None:
    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    _games_table(dynamodb)
    frames = _frames_table(dynamodb)
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    frame = {"type": "ABORTED", "phase": "1901-SPRING-MOVEMENT", "timestamp": "t", "payload": {}}

    write_terminal_frame("abc", frame)
    write_terminal_frame("abc", frame)

    assert [item["type"] for item in frames.scan()["Items"]] == ["ABORTED"]
