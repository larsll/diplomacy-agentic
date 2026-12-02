import json
from collections.abc import Callable
from typing import Any

import pytest

from scripts.collect_model_comparison import (
    build_game_row,
    build_seat_rows,
    build_timeline_rows,
    competition_ranks,
    fetch_game,
    final_standings,
)

_USAGE = {
    "modelCallCount": 1,
    "failedCallCount": 0,
    "inputTokens": 1000,
    "outputTokens": 100,
    "cacheReadInputTokens": 0,
    "cacheWriteInputTokens": 0,
    "provider": "bedrock-runtime",
    "modelId": "global.anthropic.claude-haiku-5-5",
}


def _game(frames: list[dict[str, Any]], stats: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "gameId": "g1",
        "meta": {
            "status": "COMPLETED",
            "totalSpendUsd": 1,
            "stats": stats or {"endReason": "TURN_LIMIT", "winners": ["FRANCE"]},
            "resolvedConfig": {
                "timing": {"maxGameTurns": 15},
                "powers": {
                    "FRANCE": {
                        "provider": "bedrock-runtime",
                        "modelId": "global.anthropic.claude-haiku-5-5",
                        "additionalInstructions": None,
                    },
                    "GERMANY": {
                        "provider": "bedrock-mantle",
                        "modelId": "qwen.qwen3-32b",
                        "additionalInstructions": None,
                    },
                },
            },
        },
        "frames": frames,
    }


def _frames() -> list[dict[str, Any]]:
    phase = "1901-SPRING-MOVEMENT"
    return [
        {"SK": "FRAME#00001", "type": "BOARD_STATE", "phase": phase, "payload": {
            "supplyCenters": {"FRANCE": ["Paris", "Brest"], "GERMANY": ["Berlin"]},
            "units": [{"power": "FRANCE", "type": "ARMY", "location": "Paris"}],
        }},
        # Two messages and a READY frame repeat one request's usage and must count once.
        {"SK": "FRAME#00002", "type": "MESSAGE", "phase": phase,
         "payload": {"from": "FRANCE", "to": "GERMANY", "round": 1, "tokenUsage": _USAGE}},
        {"SK": "FRAME#00003", "type": "MESSAGE", "phase": phase,
         "payload": {"from": "FRANCE", "to": "PUBLIC", "round": 1, "tokenUsage": _USAGE}},
        {"SK": "FRAME#00004", "type": "NEGOTIATION_READY", "phase": phase,
         "payload": {"power": "FRANCE", "round": 1, "tokenUsage": _USAGE}},
        {"SK": "FRAME#00005", "type": "DEGRADED_EVENT", "phase": phase, "payload": {
            "power": "GERMANY", "reason": "ILLEGAL_ORDER", "stage": "ORDERS", "fallback": "SALVAGE",
            "tokenUsage": {**_USAGE, "modelId": "qwen.qwen3-32b", "provider": "bedrock-mantle"},
        }},
        {"SK": "FRAME#00006", "type": "DEGRADED_EVENT", "phase": phase, "payload": {
            "power": "GERMANY", "reason": "UNEXPECTED_ERROR", "stage": "DIARY", "fallback": "SKIP",
        }},
        {"SK": "FRAME#00007", "type": "DEGRADED_EVENT", "phase": phase, "payload": {
            "power": "NARRATOR", "reason": "AGENT_BUSY", "stage": "NARRATION", "fallback": "SKIP",
        }},
        {"SK": "FRAME#00008", "type": "RESOLUTION", "phase": phase, "payload": [
            {"type": "MOVE", "power": "FRANCE", "attributedTo": "AGENT",
             "complexity": "LOW", "classification": "OFFENSIVE", "result": "succeeded"},
            {"type": "SUPPORT", "power": "FRANCE", "attributedTo": "AGENT",
             "complexity": "HIGH", "classification": "DEFENSIVE", "result": "support cut"},
            {"type": "HOLD", "power": "GERMANY", "attributedTo": "SYSTEM_DEFAULT",
             "complexity": "LOW", "result": "held"},
            {"type": "BUILD", "power": "FRANCE", "attributedTo": "AGENT", "result": "built"},
        ]},
        {"SK": "FRAME#00009", "type": "ELIMINATION", "phase": "1901-WINTER-ADJUSTMENT",
         "payload": {"powers": ["GERMANY"]}},
        {"SK": "FRAME#00010", "type": "GAME_END", "phase": "1902-SPRING-MOVEMENT", "payload": {
            "reason": "TURN_LIMIT",
            "standings": [
                {"power": "FRANCE", "supplyCenters": 5},
                {"power": "GERMANY", "supplyCenters": 0},
            ],
        }},
    ]


def test_competition_ranks_share_the_better_rank_on_ties() -> None:
    assert competition_ranks({"A": 5, "B": 5, "C": 2, "D": 0, "E": 0}) == {
        "A": 1,
        "B": 1,
        "C": 3,
        "D": 4,
        "E": 4,
    }


def test_final_standings_falls_back_to_last_board_state() -> None:
    board = {"type": "BOARD_STATE", "payload": {"supplyCenters": {"FRANCE": ["Paris"], "ITALY": []}}}

    assert final_standings([board]) == {"FRANCE": 1, "ITALY": 0}


def test_seat_rows_count_usage_degraded_and_orders_per_seat() -> None:
    rows = {row["power"]: row for row in build_seat_rows(3, _game(_frames()), ["qwen.qwen3-32b"])}
    france, germany = rows["FRANCE"], rows["GERMANY"]

    assert (france["game"], france["finalSupplyCenters"], france["rank"]) == (3, 5, 1)
    assert france["winner"] is True
    assert france["peakSupplyCenters"] == 2
    assert france["requests"] == 1
    assert france["inputTokens"] == 1000
    assert france["scored"] is True
    assert (france["movementOrders"], france["highOrders"], france["mediumHighShare"]) == (2, 1, 0.5)
    assert (france["moves"], france["movesSucceeded"], france["supportsCut"]) == (1, 1, 1)
    assert (france["offensiveOrders"], france["defensiveOrders"]) == (1, 1)
    assert (france["movesLow"], france["movesLowSucceeded"]) == (1, 1)
    assert (france["movesMedium"], france["movesHigh"], france["movesHighSucceeded"]) == (0, 0, 0)

    assert germany["scored"] is False
    assert germany["eliminated"] is True
    assert germany["eliminatedPhase"] == "1901-WINTER-ADJUSTMENT"
    assert germany["degradedTotal"] == 2
    assert (germany["degradedQuality"], germany["degradedInfra"]) == (1, 1)
    assert germany["degradedSalvage"] == 1
    assert germany["degraded_ILLEGAL_ORDER"] == 1
    assert germany["degradedStage_ORDERS"] == 1
    assert germany["systemDefaultOrders"] == 1
    assert germany["movementOrders"] == 0
    assert germany["mediumHighShare"] == ""


def test_game_row_reports_narrator_degraded_and_controls() -> None:
    row = build_game_row(3, _game(_frames()))

    assert row["narratorDegraded"] == 1
    assert row["winners"] == "FRANCE"
    assert row["boardStates"] == 1
    assert '"maxGameTurns": 15' in row["controls"]


def test_game_row_lists_powers_with_additional_instructions_including_legacy_ones() -> None:
    game = _game(_frames())
    seats = game["meta"]["resolvedConfig"]["powers"]
    seats["FRANCE"]["additionalInstructions"] = "Be bold."
    seats["GERMANY"]["promptOverride"] = "Legacy text."

    row = build_game_row(3, game)

    assert '"additionalInstructions": ["FRANCE", "GERMANY"]' in row["controls"]


def test_timeline_rows_cover_every_power_with_centers_or_units() -> None:
    rows = build_timeline_rows(1, _game(_frames()))

    assert [(r["power"], r["supplyCenters"], r["units"]) for r in rows] == [
        ("FRANCE", 2, 1),
        ("GERMANY", 1, 0),
    ]


def test_fetch_game_scrubs_the_creator_and_returns_the_frames_in_order(
    data_tables: tuple[Any, Any], stack_lookup: Callable[..., None]
) -> None:
    games, frames = data_tables
    stack_lookup("scripts.collect_model_comparison")
    games.put_item(
        Item={
            "PK": "GAME#g1",
            "SK": "META",
            "status": "COMPLETED",
            "createdBy": "cognito-sub-1234",
        }
    )
    for number in (2, 1):
        frames.put_item(Item={"PK": "GAME#g1", "SK": f"FRAME#{number:05d}", "type": "MESSAGE"})
    frames.put_item(Item={"PK": "GAME#other", "SK": "FRAME#00001", "type": "MESSAGE"})

    game = fetch_game("test", "eu-central-1", "g1")

    assert game["meta"] == {"PK": "GAME#g1", "SK": "META", "status": "COMPLETED"}
    assert "cognito-sub-1234" not in json.dumps(game, default=str)
    assert [frame["SK"] for frame in game["frames"]] == ["FRAME#00001", "FRAME#00002"]


def test_fetch_game_rejects_an_unknown_game(
    data_tables: tuple[Any, Any], stack_lookup: Callable[..., None]
) -> None:
    stack_lookup("scripts.collect_model_comparison")

    with pytest.raises(LookupError, match="Game missing not found in stage test"):
        fetch_game("test", "eu-central-1", "missing")


def test_collector_default_output_holds_the_raw_games_the_showcase_exporter_reads() -> None:
    from scripts.collect_model_comparison import DEFAULT_OUT_DIR
    from scripts.export_showcase_data import DEFAULT_RAW_DIR, REPO_ROOT

    assert REPO_ROOT / DEFAULT_OUT_DIR / "raw" == DEFAULT_RAW_DIR


def test_fetch_game_reads_the_frames_in_the_requested_region(
    data_tables: tuple[Any, Any],
    stack_lookup: Callable[..., None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    games, _ = data_tables
    stack_lookup("scripts.collect_model_comparison")
    games.put_item(Item={"PK": "GAME#g1", "SK": "META", "status": "COMPLETED"})
    regions: list[str | None] = []
    monkeypatch.setattr(
        "scripts.collect_model_comparison.fetch_frames",
        lambda _table, _game, region=None: regions.append(region) or [],
    )

    fetch_game("test", "eu-central-1", "g1")

    assert regions == ["eu-central-1"]
