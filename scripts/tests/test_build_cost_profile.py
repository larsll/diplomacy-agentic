from __future__ import annotations

from typing import Any

import pytest

from scripts.build_cost_profile import (
    NARRATOR_MODEL_ID,
    build_profile,
    collect_turns,
    fit_entry,
    measure_activity,
)

_MODEL = "google.gemma-4-31b"
_CONFIG = {
    "powers": {
        "FRANCE": {"provider": "bedrock-mantle", "modelId": _MODEL},
        "GERMANY": {"provider": "bedrock-mantle", "modelId": _MODEL},
    },
    "timing": {"maxNegotiationRounds": 2, "maxGameTurns": 1},
}


def _usage(input_tokens: int, output_tokens: int = 100, **extra: int) -> dict[str, int]:
    return {
        "modelCallCount": 1,
        "inputTokens": input_tokens,
        "outputTokens": output_tokens,
        "cacheReadInputTokens": extra.get("cache_read", 0),
        "cacheWriteInputTokens": 0,
    }


def _frame(frame_type: str, phase: str, payload: dict[str, Any], sk: str = "F") -> dict[str, Any]:
    return {"type": frame_type, "phase": phase, "SK": f"FRAME#{sk}", "payload": payload}


def _turn(kind: str, phase: str, input_tokens: int, **overrides: Any) -> dict[str, Any]:
    turn = {
        "kind": kind,
        "model": _MODEL,
        "phase": phase,
        "phaseType": phase.split("-")[2][0],
        "index": 0,
        "actor": "FRANCE",
        "calls": 1,
        "input": input_tokens,
        "output": 100,
        "cacheRead": 0,
        "cacheWrite": 0,
    }
    return turn | overrides


def test_collect_turns_counts_a_negotiation_turn_once_across_its_frames() -> None:
    usage = _usage(8000)
    frames = [
        _frame("MESSAGE", "1901-SPRING-MOVEMENT", {"from": "FRANCE", "round": 1, "tokenUsage": usage}, "1"),
        _frame("MESSAGE", "1901-SPRING-MOVEMENT", {"from": "FRANCE", "round": 1, "tokenUsage": usage}, "2"),
        _frame("NEGOTIATION_READY", "1901-SPRING-MOVEMENT", {"power": "FRANCE", "tokenUsage": usage}, "3"),
    ]

    turns = collect_turns(frames, _CONFIG)

    assert [(t["kind"], t["model"], t["input"]) for t in turns] == [("NEGOTIATION", _MODEL, 8000)]


def test_collect_turns_attributes_narration_to_the_narrator_and_ignores_unmeasured_frames() -> None:
    frames = [
        _frame("NARRATION", "1901-SPRING-MOVEMENT", {"tokenUsage": _usage(1500)}, "1"),
        _frame("ORDER_SUBMITTED", "1901-SPRING-MOVEMENT", {"power": "FRANCE"}, "2"),
    ]

    turns = collect_turns(frames, _CONFIG)

    assert [(t["kind"], t["model"]) for t in turns] == [("NARRATION", NARRATOR_MODEL_ID)]


def test_collect_turns_indexes_phases_by_season() -> None:
    frames = [
        _frame("ORDER_SUBMITTED", "1902-WINTER-ADJUSTMENT", {"power": "GERMANY", "tokenUsage": _usage(9000)}),
    ]

    (turn,) = collect_turns(frames, _CONFIG)

    assert (turn["index"], turn["phaseType"], turn["actor"]) == (5, "A", "GERMANY")


def test_fit_entry_recovers_linear_prompt_growth() -> None:
    turns = [_turn("ORDERS", "1901-SPRING-MOVEMENT", 10_000 + 5_000 * i, index=i) for i in range(10)]

    entry = fit_entry(turns)

    assert entry["inputIntercept"] == 10_000
    assert entry["inputSlope"] == 5_000
    assert entry["inputMax"] <= 55_000


def test_fit_entry_models_cache_hits_separately_from_the_prompt() -> None:
    turns = [
        _turn("ORDERS", "1901-SPRING-MOVEMENT", 10_000, index=i, cacheRead=2_000 * i) for i in range(10)
    ]

    entry = fit_entry(turns)

    assert (entry["cacheReadIntercept"], entry["cacheReadSlope"]) == (0, 2_000)


def test_measure_activity_relates_every_kind_to_movement_orders() -> None:
    movement = "1901-SPRING-MOVEMENT"
    turns = [
        *[_turn("ORDERS", movement, 1000) for _ in range(4)],
        *[_turn("NEGOTIATION", movement, 1000) for _ in range(8)],
        *[_turn("DIARY", movement, 1000) for _ in range(2)],
        *[_turn("ORDERS", "1901-FALL-RETREAT", 1000)],
        *[_turn("DIARY", "1901-WINTER-ADJUSTMENT", 1000) for _ in range(2)],
        *[_turn("ORDERS", "1901-WINTER-ADJUSTMENT", 1000)],
        _turn("NARRATION", movement, 1000),
    ]

    activity = measure_activity([{"id": "g", "config": _CONFIG, "turns": turns}])

    assert activity == {
        "negotiationRoundFraction": 1.0,
        "diaryPerMovementPhase": 0.5,
        "retreatOrdersPerMovementPhase": 0.25,
        "diaryPerAdjustmentPhase": 1.0,
        "ordersPerAdjustmentPhase": 0.5,
        "narrationsPerMovementPhase": 1.0,
    }


def test_build_profile_falls_back_to_pooled_entries_for_sparse_models() -> None:
    movement = "1901-SPRING-MOVEMENT"
    turns = [_turn("ORDERS", movement, 5_000 + i, index=i % 3) for i in range(12)]
    turns += [_turn("NEGOTIATION", movement, 5_000 + i, index=i % 3) for i in range(6)]
    game = {"id": "g", "status": "ABORTED", "config": _CONFIG, "turns": turns}

    profile = build_profile([game], ["dev"])

    assert set(profile["models"][_MODEL]) == {"ORDERS"}
    assert set(profile["default"]) == {"ORDERS", "NEGOTIATION"}
    assert profile["range"] == {"low": 1.0, "high": 1.0}


@pytest.mark.parametrize("status", ["ABORTED", "FAILED", "BUDGET_STOPPED"])
def test_unfinished_games_do_not_set_the_range(status: str) -> None:
    movement = "1901-SPRING-MOVEMENT"
    turns = [_turn("ORDERS", movement, 5_000) for _ in range(10)]

    profile = build_profile(
        [{"id": str(i), "status": status, "config": _CONFIG, "turns": turns} for i in range(6)],
        ["dev"],
    )

    assert profile["source"]["backtestGames"] == 0
