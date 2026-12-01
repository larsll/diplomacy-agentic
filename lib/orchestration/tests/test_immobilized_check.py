from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import patch

import boto3
import pytest
from moto import mock_aws

from orchestration.frame_writer import write_frame
from orchestration.immobilized_check import lambda_handler

GAME_KEY = {"PK": "GAME#game-123", "SK": "META"}
EVENT = {"gameId": "game-123", "phase": "1901-SPRING-MOVEMENT", "timestamp": "2026-09-21T00:00:00Z"}


class Tables:
    def __init__(self, games: Any, frames: Any) -> None:
        self.games = games
        self.frames = frames

    def meta(self) -> dict[str, Any]:
        item: dict[str, Any] = self.games.get_item(Key=GAME_KEY)["Item"]
        return item

    def frame_types(self) -> list[str]:
        items = self.frames.query(
            KeyConditionExpression=boto3.dynamodb.conditions.Key("PK").eq("GAME#game-123")
        )["Items"]
        return [item["type"] for item in items]


@pytest.fixture
def tables(monkeypatch: pytest.MonkeyPatch) -> Iterator[Tables]:
    monkeypatch.setenv("GAMES_TABLE_NAME", "games")
    monkeypatch.setenv("FRAMES_TABLE_NAME", "frames")
    with mock_aws():
        dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
        yield Tables(_table(dynamodb, "games"), _table(dynamodb, "frames"))


def _start(tables: Tables, limit: int | None = 1) -> None:
    timing: dict[str, Any] = {} if limit is None else {"maxImmobilizedSeasons": limit}
    tables.games.put_item(
        Item={
            **GAME_KEY,
            "status": "RUNNING",
            "resolvedConfig": {
                "timing": timing,
                "powers": {"FRANCE": {}, "GERMANY": {}},
            },
        }
    )


def _frame(frame_type: str, payload: Any, phase: str = "1901-SPRING-MOVEMENT") -> None:
    write_frame(
        "game-123",
        {
            "type": frame_type,
            "phase": phase,
            "timestamp": "2026-09-21T00:00:00Z",
            "payload": payload,
        },
    )


def _degraded(power: str, stage: str = "ORDERS", **extra: Any) -> None:
    _frame(
        "DEGRADED_EVENT",
        {"power": power, "stage": stage, "reason": "TIMEOUT", "fallback": "HOLD", **extra},
    )


def _healthy_season(power: str) -> None:
    _frame("DIARY_ENTRY", {"power": power, "entry": "ok"}, "1901-SPRING-RETREAT")


def test_aborts_when_every_invocation_of_a_power_degraded(tables: Tables) -> None:
    _start(tables)
    _healthy_season("GERMANY")
    _degraded("FRANCE", "NEGOTIATION")
    _degraded("FRANCE", "ORDERS")
    _degraded("FRANCE", "DIARY")

    assert lambda_handler(EVENT, None) == {"aborted": True}

    meta = tables.meta()
    assert meta["status"] == "ABORTED"
    assert meta["stats"]["endReason"] == "IMMOBILIZED_POWER"
    assert tables.frame_types()[-1] == "GAME_ABORTED"
    abort = tables.frames.get_item(Key={"PK": "GAME#game-123", "SK": "FRAME#00005"})["Item"]
    assert abort["payload"] == {
        "reason": "IMMOBILIZED_POWER",
        "power": "FRANCE",
        "season": "1901-SPRING",
        "consecutiveSeasons": 1,
        "maxImmobilizedSeasons": 1,
        "failures": [
            {"stage": "NEGOTIATION", "reason": "TIMEOUT"},
            {"stage": "ORDERS", "reason": "TIMEOUT"},
            {"stage": "DIARY", "reason": "TIMEOUT"},
        ],
    }


@pytest.mark.parametrize(
    ("frame_type", "payload"),
    [
        ("MESSAGE", {"from": "FRANCE", "to": "GERMANY", "content": "hi"}),
        ("ORDER_SUBMITTED", {"power": "FRANCE", "orders": ["A PAR H"]}),
        ("DIARY_ENTRY", {"power": "FRANCE", "entry": "x"}),
        ("NEGOTIATION_READY", {"power": "FRANCE"}),
        ("NEGOTIATION_PASS", {"power": "FRANCE"}),
        ("DEGRADED_EVENT", {"power": "FRANCE", "stage": "ORDERS", "fallback": "SALVAGE"}),
    ],
)
def test_any_valid_response_keeps_the_power_mobile(
    tables: Tables, frame_type: str, payload: dict[str, Any]
) -> None:
    _start(tables)
    _degraded("FRANCE")
    _frame(frame_type, payload)

    assert lambda_handler(EVENT, None) == {"aborted": False}
    assert tables.meta()["status"] == "RUNNING"
    assert tables.meta()["immobility"]["streaks"] == {"FRANCE": 0}


def test_frames_with_list_payloads_are_skipped(tables: Tables) -> None:
    _start(tables)
    # Real RESOLUTION frames carry a list of order outcomes; BOARD_STATE is a dict without a power.
    _frame("RESOLUTION", [{"power": "FRANCE", "order": "A PAR H", "result": "SUCCESS"}])
    _frame("BOARD_STATE", {"phase": "1901-SPRING-MOVEMENT", "units": []})
    _degraded("FRANCE")

    assert lambda_handler(EVENT, None) == {"aborted": True}


def test_blocked_build_frames_and_unknown_powers_are_ignored(tables: Tables) -> None:
    _start(tables)
    _frame("ORDER_SUBMITTED", {"power": "FRANCE", "blockedReason": "NO_SUPPLY_CENTER"})
    _degraded("NARRATOR", "NARRATION")
    _healthy_season("GERMANY")

    assert lambda_handler(EVENT, None) == {"aborted": False}
    assert tables.meta()["immobility"]["streaks"] == {"GERMANY": 0}


def test_powers_without_invocations_are_neither_failed_nor_reset(tables: Tables) -> None:
    _start(tables, limit=2)
    _degraded("FRANCE")
    assert lambda_handler(EVENT, None) == {"aborted": False}

    _healthy_season("GERMANY")
    assert lambda_handler(EVENT, None) == {"aborted": False}
    assert tables.meta()["immobility"]["streaks"] == {"FRANCE": 1, "GERMANY": 0}


def test_streak_accumulates_across_seasons_and_resets_on_a_response(tables: Tables) -> None:
    _start(tables, limit=3)
    for _ in range(2):
        _degraded("FRANCE")
        assert lambda_handler(EVENT, None) == {"aborted": False}
    assert tables.meta()["immobility"]["streaks"] == {"FRANCE": 2}

    _healthy_season("FRANCE")
    assert lambda_handler(EVENT, None) == {"aborted": False}
    assert tables.meta()["immobility"]["streaks"] == {"FRANCE": 0}

    for _ in range(2):
        _degraded("FRANCE")
        assert lambda_handler(EVENT, None) == {"aborted": False}
    _degraded("FRANCE")
    assert lambda_handler(EVENT, None) == {"aborted": True}
    assert tables.meta()["status"] == "ABORTED"


def test_cursor_excludes_frames_of_earlier_seasons(tables: Tables) -> None:
    _start(tables, limit=2)
    _degraded("FRANCE")
    assert lambda_handler(EVENT, None) == {"aborted": False}
    cursor = tables.meta()["immobility"]["cursor"]
    assert cursor == Decimal(1)

    _healthy_season("GERMANY")
    assert lambda_handler(EVENT, None) == {"aborted": False}
    assert tables.meta()["immobility"]["cursor"] == Decimal(2)


@pytest.mark.parametrize("limit", [0, None])
def test_zero_limit_disables_and_missing_limit_defaults_to_one(
    tables: Tables, limit: int | None
) -> None:
    _start(tables, limit=limit)
    _degraded("FRANCE")

    assert lambda_handler(EVENT, None) == {"aborted": limit is None}


def test_does_not_overwrite_a_game_that_already_stopped(tables: Tables) -> None:
    _start(tables)
    tables.games.update_item(
        Key=GAME_KEY,
        UpdateExpression="SET #s = :s",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":s": "ABORTED"},
    )
    _degraded("FRANCE")

    assert lambda_handler(EVENT, None) == {"aborted": False}
    assert "GAME_ABORTED" not in tables.frame_types()


def test_an_abort_interrupted_before_finalizing_completes_on_retry(tables: Tables) -> None:
    _start(tables)
    _degraded("FRANCE")
    with (
        patch("orchestration.immobilized_check.finalize_game", side_effect=RuntimeError("down")),
        pytest.raises(RuntimeError),
    ):
        lambda_handler(EVENT, None)
    assert tables.meta()["status"] == "RUNNING"

    assert lambda_handler(EVENT, None) == {"aborted": True}

    assert tables.meta()["status"] == "ABORTED"
    assert tables.meta()["stats"]["endReason"] == "IMMOBILIZED_POWER"
    assert tables.frame_types().count("GAME_ABORTED") == 1


def _abort_frame(tables: Tables) -> dict[str, Any]:
    items = tables.frames.query(
        KeyConditionExpression=boto3.dynamodb.conditions.Key("PK").eq("GAME#game-123")
    )["Items"]
    (abort,) = [item for item in items if item["type"] == "GAME_ABORTED"]
    return dict(abort)


def test_the_aborted_season_comes_from_the_failing_frame_not_the_check_time(
    tables: Tables,
) -> None:
    _start(tables)
    _degraded("FRANCE")

    lambda_handler({**EVENT, "phase": "1901-FALL-MOVEMENT"}, None)

    abort = _abort_frame(tables)
    assert abort["phase"] == "1901-FALL-MOVEMENT"
    assert abort["payload"]["season"] == "1901-SPRING"


@pytest.mark.parametrize(
    ("failure_phase", "check_phase", "season"),
    [
        ("not-a-phase", "1901-FALL-MOVEMENT", "1901-FALL"),
        ("not-a-phase", "also-not-a-phase", None),
    ],
)
def test_the_aborted_season_falls_back_to_the_check_phase_then_to_none(
    tables: Tables, failure_phase: str, check_phase: str, season: str | None
) -> None:
    _start(tables)
    _frame(
        "DEGRADED_EVENT",
        {"power": "FRANCE", "stage": "ORDERS", "reason": "TIMEOUT", "fallback": "HOLD"},
        failure_phase,
    )

    lambda_handler({**EVENT, "phase": check_phase}, None)

    assert _abort_frame(tables)["payload"]["season"] == season


def test_the_abort_frame_uses_the_event_timestamp_or_the_current_time(tables: Tables) -> None:
    _start(tables)
    _degraded("FRANCE")
    lambda_handler(EVENT, None)
    assert _abort_frame(tables)["timestamp"] == EVENT["timestamp"]


def test_the_abort_frame_is_stamped_with_the_current_time_when_the_event_has_none(
    tables: Tables,
) -> None:
    _start(tables)
    _degraded("FRANCE")

    lambda_handler({"gameId": "game-123", "phase": "1901-SPRING-MOVEMENT"}, None)

    stamped = datetime.fromisoformat(_abort_frame(tables)["timestamp"])
    assert abs(datetime.now(UTC) - stamped).total_seconds() < 60


def _table(dynamodb: Any, name: str) -> Any:
    return dynamodb.create_table(
        TableName=name,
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
