from typing import Any

import boto3
from moto import mock_aws

from orchestration.game_finalizer import compute_stats, finalize_game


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
    games.put_item(Item={"PK": "GAME#abc", "SK": "META", "status": "ABORTED"})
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
