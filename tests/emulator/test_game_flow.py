"""End-to-end game flows: the synthesized state machine, real Lambdas and engine, scripted agents.

Each test plays one short game on a fresh emulator (see conftest.py). The agent turns are scripted
by ``turn_stub.py``; everything else (API handlers, frame writer, budget and immobility checks,
the pydip engine, IAM policies and the state machine definition) is what CDK synthesizes.
"""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

import pytest

from tests.emulator.app import Deploy, GameRun, api_event

POWERS = {"AUSTRIA", "ENGLAND", "FRANCE", "GERMANY", "ITALY", "RUSSIA", "TURKEY"}
# One game year (Spring, Fall, Winter) with a single negotiation round keeps each game short.
SHORT_GAME: dict[str, Any] = {"timing": {"maxGameTurns": 1, "maxNegotiationRounds": 1}}


def _config(**timing: int) -> dict[str, Any]:
    return {"timing": {**SHORT_GAME["timing"], **timing}}


def _degraded(run: GameRun, stage: str) -> list[dict[str, Any]]:
    return [
        frame["payload"]
        for frame in run.frames_of("DEGRADED_EVENT")
        if frame["payload"]["stage"] == stage
    ]


def _assert_ended_naturally(run: GameRun) -> None:
    assert run.status == "SUCCEEDED", run.execution.get("cause")
    (game_end,) = run.frames_of("GAME_END")
    assert game_end["payload"]["reason"] == "TURN_LIMIT"
    assert run.frames[-1]["type"] == "GAME_END"


def test_two_year_game_completes_and_api_reports_completed(deploy: Deploy) -> None:
    app = deploy()
    run = app.play(_config(maxGameTurns=2))

    _assert_ended_naturally(run)
    assert run.states_entered()[-1] == "WriteGameEnd"
    # The year-end path advances the turn counter exactly once before the turn limit ends it.
    assert run.states_entered().count("IncrementTurn") == 1
    # Every frame got a distinct, gap-free sequence number from the atomic counter.
    assert [frame["SK"] for frame in run.frames] == [
        f"FRAME#{sequence:05d}" for sequence in range(1, len(run.frames) + 1)
    ]
    assert run.frames[0]["type"] == "BOARD_STATE"
    assert run.frames[0]["phase"] == "1901-SPRING-MOVEMENT"
    assert not run.frames_of("DEGRADED_EVENT")
    resolved = [frame["phase"] for frame in run.frames_of("RESOLUTION")]
    assert resolved == [
        f"{year}-{season}"
        for year in (1901, 1902)
        for season in ("SPRING-MOVEMENT", "FALL-MOVEMENT", "WINTER-ADJUSTMENT")
    ]
    # The narrator runs before each negotiation: Spring and Fall of both years (Winter has none).
    assert [frame["phase"] for frame in run.frames_of("NARRATION")] == [
        "1901-SPRING-MOVEMENT",
        "1901-FALL-MOVEMENT",
        "1902-SPRING-MOVEMENT",
        "1902-FALL-MOVEMENT",
    ]
    standings = run.frames_of("GAME_END")[0]["payload"]["standings"]
    assert {standing["power"] for standing in standings} == POWERS

    # The execution only writes frames; GET /games/{id} reconciles the terminal status.
    response = app.call_api(
        "api.get_game.lambda_handler",
        api_event(groups="GameViewers", path_parameters={"gameId": run.game_id}),
    )
    assert response["statusCode"] == 200
    assert json.loads(response["body"])["status"] == "COMPLETED"
    app.refresh(run)
    assert run.meta["status"] == "COMPLETED"
    assert run.meta["stats"]["endReason"] == "TURN_LIMIT"
    assert run.meta["stats"]["frameCount"] == len(run.frames)
    assert run.meta["stats"]["turnCount"] == 4


@pytest.mark.parametrize(("not_ready", "expected_rounds"), [(False, [1]), (True, [1, 2, 3])])
def test_negotiation_ends_when_all_ready_or_at_the_round_limit(
    deploy: Deploy, not_ready: bool, expected_rounds: list[int]
) -> None:
    run = deploy({"notReady": not_ready}).play(_config(maxNegotiationRounds=3))

    _assert_ended_naturally(run)
    negotiation = run.frames_of("NEGOTIATION_PASS" if not_ready else "NEGOTIATION_READY")
    for phase in ("1901-SPRING-MOVEMENT", "1901-FALL-MOVEMENT"):
        rounds = Counter(
            frame["payload"]["round"] for frame in negotiation if frame["phase"] == phase
        )
        assert sorted(rounds) == expected_rounds
        assert set(rounds.values()) == {len(POWERS)}


def test_negotiation_infra_failure_is_degraded_and_keeps_the_round_open(deploy: Deploy) -> None:
    run = deploy({"fail": {"NEGOTIATION": ["ENGLAND"]}}).play(_config(maxNegotiationRounds=2))

    _assert_ended_naturally(run)
    degraded = _degraded(run, "NEGOTIATION")
    # ENGLAND never declares readiness, so both rounds run in Spring and in Fall.
    assert [(event["power"], event["round"]) for event in degraded] == [
        ("ENGLAND", 1),
        ("ENGLAND", 2),
    ] * 2
    assert {(event["reason"], event["fallback"]) for event in degraded} == {("TIMEOUT", "SKIP")}
    assert "Scripted NEGOTIATION infrastructure failure" in degraded[0]["detail"]


def test_orders_infra_failure_falls_back_to_hold_without_aborting(deploy: Deploy) -> None:
    run = deploy({"fail": {"ORDERS": ["FRANCE"]}}).play(SHORT_GAME)

    # FRANCE still negotiates and writes diaries, so it is not immobilized (default limit: 1).
    _assert_ended_naturally(run)
    degraded = _degraded(run, "ORDERS")
    assert [event["power"] for event in degraded] == ["FRANCE", "FRANCE"]
    first = degraded[0]
    assert (first["reason"], first["fallback"]) == ("TIMEOUT", "HOLD")
    assert first["tokenUsage"]["failedCallCount"] == 1
    assert first["tokenUsage"]["modelCallCount"] == 0
    assert (
        first["tokenUsage"]["modelId"] == run.meta["resolvedConfig"]["powers"]["FRANCE"]["modelId"]
    )
    assert "WriteOrdersInfraFailure" in run.states_entered()


def test_narrator_infra_failure_clears_narration_and_the_game_continues(deploy: Deploy) -> None:
    run = deploy({"fail": {"NARRATION": ["NARRATOR"]}}).play(SHORT_GAME)

    _assert_ended_naturally(run)
    degraded = _degraded(run, "NARRATION")
    # Welcome narration plus the recap before Fall.
    assert len(degraded) == 2
    assert {(event["power"], event["fallback"]) for event in degraded} == {("NARRATOR", "SKIP")}
    assert "modelId" not in degraded[0]["tokenUsage"]
    assert "ClearNarration" in run.states_entered()
    assert not run.frames_of("NARRATION")


def test_diary_infra_failure_is_degraded_and_the_game_continues(deploy: Deploy) -> None:
    run = deploy({"fail": {"DIARY": ["ITALY"]}}).play(SHORT_GAME)

    # ITALY still negotiates and submits orders, so it is not immobilized.
    _assert_ended_naturally(run)
    degraded = _degraded(run, "DIARY")
    # The Spring and Fall diaries, then the Winter builds diary.
    assert len(degraded) == 3
    assert {(event["power"], event["reason"], event["fallback"]) for event in degraded} == {
        ("ITALY", "TIMEOUT", "SKIP")
    }
    assert {"WriteDiaryInfraFailure", "WriteBuildsDiaryInfraFailure"} <= set(run.states_entered())
    assert "ITALY" not in {frame["payload"]["power"] for frame in run.frames_of("DIARY_ENTRY")}


def test_immobilized_power_aborts_the_game(deploy: Deploy) -> None:
    every_stage = {stage: ["FRANCE"] for stage in ("NEGOTIATION", "ORDERS", "DIARY")}
    run = deploy({"fail": every_stage}).play(_config(maxImmobilizedSeasons=1))

    assert run.status == "SUCCEEDED", run.execution.get("cause")
    assert run.states_entered()[-1] == "GameAborted"
    assert not run.frames_of("GAME_END")
    (aborted,) = run.frames_of("GAME_ABORTED")
    assert aborted["payload"]["reason"] == "IMMOBILIZED_POWER"
    assert aborted["payload"]["power"] == "FRANCE"
    assert aborted["payload"]["season"] == "1901-SPRING"
    assert run.meta["status"] == "ABORTED"
    assert run.meta["stats"]["endReason"] == "IMMOBILIZED_POWER"


def test_exceeding_the_budget_stops_the_game_after_the_season(deploy: Deploy) -> None:
    run = deploy({"spendUsdPerOrdersTurn": 1.0}).play(
        {**SHORT_GAME, "budget": {"maxSpendUsd": 5.0}}
    )

    assert run.status == "SUCCEEDED", run.execution.get("cause")
    assert run.states_entered()[-1] == "BudgetStopped"
    assert not run.frames_of("GAME_END")
    (stopped,) = run.frames_of("BUDGET_STOPPED")
    # Seven orders turns at $1 each in Spring 1901, checked once the season completes.
    assert stopped["phase"] == "1901-FALL-MOVEMENT"
    assert stopped["payload"]["totalSpendUsd"] == 7
    assert stopped["payload"]["maxSpendUsd"] == 5
    assert run.meta["status"] == "BUDGET_STOPPED"
    assert run.meta["totalSpendUsd"] == 7


@pytest.mark.parametrize("failing_stage", [None, "RETREATS", "BUILDS"])
def test_dislodged_unit_gets_a_retreat_phase_and_a_winter_build(
    deploy: Deploy, failing_stage: str | None
) -> None:
    move = {"type": "MOVE"}
    scenario = {
        "orders": {
            "1901-SPRING-MOVEMENT": {
                "AUSTRIA": [{**move, "location": "Vienna", "destination": "Galicia"}],
                "RUSSIA": [{**move, "location": "Moscow", "destination": "Ukraine"}],
            },
            "1901-FALL-MOVEMENT": {
                "RUSSIA": [
                    {**move, "location": "Warsaw", "destination": "Galicia"},
                    {
                        "type": "SUPPORT",
                        "location": "Ukraine",
                        "source": "Warsaw",
                        "destination": "Galicia",
                    },
                ],
            },
        }
    }
    run = deploy({**scenario, "fail": {failing_stage: ["AUSTRIA"]} if failing_stage else {}}).play(
        SHORT_GAME
    )

    _assert_ended_naturally(run)
    # Only the dislodged power retreats, and only AUSTRIA (2 units, 3 centers) adjusts in Winter.
    assert run.states_entered().count("InvokeRetreatTurn") == 1
    assert run.states_entered().count("InvokeBuildTurn") == 1
    submitted = {
        (frame["phase"], frame["payload"]["power"]) for frame in run.frames_of("ORDER_SUBMITTED")
    }
    expected_turns = {"RETREATS": "1901-FALL-RETREAT", "BUILDS": "1901-WINTER-ADJUSTMENT"}
    for stage, phase in expected_turns.items():
        assert ((phase, "AUSTRIA") in submitted) is (stage != failing_stage)
    degraded = [
        (frame["phase"], frame["payload"]["stage"], frame["payload"]["fallback"])
        for frame in run.frames_of("DEGRADED_EVENT")
    ]
    if failing_stage is None:
        assert degraded == []
    else:
        fallback = {"RETREATS": "DISBAND", "BUILDS": "SKIP"}[failing_stage]
        assert degraded == [(expected_turns[failing_stage], failing_stage, fallback)]

    final_board = run.frames_of("BOARD_STATE")[-1]["payload"]
    galicia = [unit for unit in final_board["units"] if unit["location"] == "Galicia"]
    assert galicia == [{"power": "RUSSIA", "type": "ARMY", "location": "Galicia"}]
    # The dislodged army had no retreat order, so it was disbanded; no build was ordered.
    assert sum(unit["power"] == "AUSTRIA" for unit in final_board["units"]) == 2
