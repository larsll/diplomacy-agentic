"""End-to-end game flows: the synthesized state machine, real Lambdas and engine, scripted agents.

Each test plays one short game on a fresh emulator (see conftest.py). The agent turns are scripted
by ``turn_stub.py``; everything else (API handlers, frame writer, budget and immobility checks,
the pydip engine, IAM policies and the state machine definition) is what CDK synthesizes.
"""

from __future__ import annotations

import json
import uuid
from collections import Counter
from datetime import UTC, datetime
from typing import Any

import boto3
import pytest

from config.game_config import merge_game_config
from engine.adjudicator import initialize_standard_game
from tests.emulator.app import Deploy, EmulatedApp, GameRun, api_event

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


def test_a_game_started_without_the_api_still_passes_the_budget_gate(deploy: Deploy) -> None:
    # `scripts/run_smoke_game.py` starts executions directly; CheckSpend needs the META item.
    app = deploy()
    run = app.play_without_api(merge_game_config(SHORT_GAME))

    _assert_ended_naturally(run)
    assert run.meta["resolvedConfig"]["budget"]["maxSpendUsd"] > 0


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
    assert {(event["reason"], event["fallback"]) for event in degraded} == {
        ("UNEXPECTED_ERROR", "SKIP")
    }
    assert "Scripted NEGOTIATION infrastructure failure" in degraded[0]["detail"]


def test_orders_infra_failure_falls_back_to_hold_without_aborting(deploy: Deploy) -> None:
    run = deploy({"fail": {"ORDERS": ["FRANCE"]}}).play(SHORT_GAME)

    # FRANCE still negotiates and writes diaries, so it is not immobilized (default limit: 1).
    _assert_ended_naturally(run)
    degraded = _degraded(run, "ORDERS")
    assert [event["power"] for event in degraded] == ["FRANCE", "FRANCE"]
    first = degraded[0]
    assert (first["reason"], first["fallback"]) == ("UNEXPECTED_ERROR", "HOLD")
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
        ("ITALY", "UNEXPECTED_ERROR", "SKIP")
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


_MOVE = {"type": "MOVE"}
# Spring: AUSTRIA Vienna->Galicia, RUSSIA Moscow->Ukraine. Fall: RUSSIA Warsaw->Galicia with
# support from Ukraine dislodges the Austrian army, leaving AUSTRIA with 3 centers and 2 units.
_DISLODGEMENT_ORDERS: dict[str, dict[str, list[dict[str, str]]]] = {
    "1901-SPRING-MOVEMENT": {
        "AUSTRIA": [{**_MOVE, "location": "Vienna", "destination": "Galicia"}],
        "RUSSIA": [{**_MOVE, "location": "Moscow", "destination": "Ukraine"}],
    },
    "1901-FALL-MOVEMENT": {
        "RUSSIA": [
            {**_MOVE, "location": "Warsaw", "destination": "Galicia"},
            {
                "type": "SUPPORT",
                "location": "Ukraine",
                "source": "Warsaw",
                "destination": "Galicia",
            },
        ],
    },
}
_RETREAT_TO_BOHEMIA = {"type": "RETREAT", "location": "Galicia", "destination": "Bohemia"}
_BUILD_VIENNA = {"type": "BUILD", "unitType": "ARMY", "location": "Vienna"}
_FALL_RETREAT = "1901-FALL-RETREAT"
_WINTER = "1901-WINTER-ADJUSTMENT"


def _austrian_locations(run: GameRun) -> set[str]:
    board = run.frames_of("BOARD_STATE")[-1]["payload"]
    return {unit["location"] for unit in board["units"] if unit["power"] == "AUSTRIA"}


def _resolution(run: GameRun, phase: str) -> list[dict[str, Any]]:
    (frame,) = [f for f in run.frames_of("RESOLUTION") if f["phase"] == phase]
    records: list[dict[str, Any]] = frame["payload"]
    return records


def _dislodgement_game(
    deploy: Deploy,
    *,
    retreat: list[dict[str, str]] | None = None,
    build: list[dict[str, str]] | None = None,
    fail: str | None = None,
) -> GameRun:
    orders = {**_DISLODGEMENT_ORDERS}
    if retreat:
        orders[_FALL_RETREAT] = {"AUSTRIA": retreat}
    if build:
        orders[_WINTER] = {"AUSTRIA": build}
    scenario: dict[str, Any] = {"orders": orders}
    if fail:
        scenario["fail"] = {fail: ["AUSTRIA"]}
    run = deploy(scenario).play(SHORT_GAME)
    _assert_ended_naturally(run)
    assert run.states_entered().count("InvokeRetreatTurn") == 1
    galicia = [
        unit
        for unit in run.frames_of("BOARD_STATE")[-1]["payload"]["units"]
        if unit["location"] == "Galicia"
    ]
    assert galicia == [{"power": "RUSSIA", "type": "ARMY", "location": "Galicia"}]
    return run


def test_a_scripted_retreat_moves_the_dislodged_unit_and_leaves_nothing_to_build(
    deploy: Deploy,
) -> None:
    run = _dislodgement_game(deploy, retreat=[_RETREAT_TO_BOHEMIA])

    # 3 centers and 3 units after the retreat: Winter asks nobody to build or disband.
    assert run.states_entered().count("InvokeBuildTurn") == 0
    assert "Bohemia" in _austrian_locations(run)
    assert len(_austrian_locations(run)) == 3
    assert not run.frames_of("DEGRADED_EVENT")
    retreat_orders = [
        frame["payload"]["orders"]
        for frame in run.frames_of("ORDER_SUBMITTED")
        if frame["phase"] == _FALL_RETREAT
    ]
    assert retreat_orders == [[_RETREAT_TO_BOHEMIA]]
    # The retreat is adjudicated by the engine, not defaulted.
    assert [
        (o["type"], o["location"], o["destination"], o["result"], o["attributedTo"])
        for o in _resolution(run, _FALL_RETREAT)
    ] == [("RETREAT", "Galicia", "Bohemia", "succeeded", "AGENT")]


def test_a_dislodged_unit_without_a_retreat_order_is_disbanded_and_a_scripted_build_replaces_it(
    deploy: Deploy,
) -> None:
    run = _dislodgement_game(deploy, build=[_BUILD_VIENNA])

    assert run.states_entered().count("InvokeBuildTurn") == 1
    # The engine's system default disbanded the unit; the scripted BUILD then raised AUSTRIA to 3.
    assert "Bohemia" not in _austrian_locations(run)
    assert "Vienna" in _austrian_locations(run)
    assert len(_austrian_locations(run)) == 3
    assert not run.frames_of("DEGRADED_EVENT")
    build_orders = [
        frame["payload"]["orders"]
        for frame in run.frames_of("ORDER_SUBMITTED")
        if frame["phase"] == _WINTER and frame["payload"]["power"] == "AUSTRIA"
    ]
    assert build_orders == [[_BUILD_VIENNA]]
    assert [
        (o["type"], o["location"], o["result"], o["attributedTo"])
        for o in _resolution(run, _FALL_RETREAT)
    ] == [("DISBAND", "Galicia", "disbanded", "SYSTEM_DEFAULT")]
    (build,) = [o for o in _resolution(run, _WINTER) if o["type"] == "BUILD"]
    assert (build["power"], build["location"], build["result"]) == (
        "AUSTRIA",
        "Vienna",
        "succeeded",
    )


def test_an_unanswered_winter_build_is_waived(deploy: Deploy) -> None:
    run = _dislodgement_game(deploy)

    assert run.states_entered().count("InvokeBuildTurn") == 1
    assert len(_austrian_locations(run)) == 2
    assert "Vienna" not in _austrian_locations(run)
    assert not run.frames_of("DEGRADED_EVENT")


def test_a_failed_retreat_turn_degrades_to_a_disband_and_the_game_goes_on(
    deploy: Deploy,
) -> None:
    run = _dislodgement_game(deploy, build=[_BUILD_VIENNA], fail="RETREATS")

    assert [
        (frame["phase"], frame["payload"]["stage"], frame["payload"]["fallback"])
        for frame in run.frames_of("DEGRADED_EVENT")
    ] == [(_FALL_RETREAT, "RETREATS", "DISBAND")]
    assert "Bohemia" not in _austrian_locations(run)
    # The retreat turn failed, but the Winter build turn still ran and its order was applied.
    assert "Vienna" in _austrian_locations(run)


def test_a_failed_builds_turn_degrades_and_the_owed_build_is_forfeited(deploy: Deploy) -> None:
    run = _dislodgement_game(deploy, build=[_BUILD_VIENNA], fail="BUILDS")

    # The Lambda labels the fallback by what is owed (SKIP for builds, DISBAND for disbands) but
    # the Step Functions catch always writes "SKIP", so the label is not asserted here (#212).
    assert [
        (frame["phase"], frame["payload"]["stage"]) for frame in run.frames_of("DEGRADED_EVENT")
    ] == [(_WINTER, "BUILDS")]
    assert len(_austrian_locations(run)) == 2
    assert "Vienna" not in _austrian_locations(run)
    assert not [
        frame
        for frame in run.frames_of("ORDER_SUBMITTED")
        if frame["phase"] == _WINTER and frame["payload"]["power"] == "AUSTRIA"
    ]


_NEUTRAL_CENTERS = [
    "Belgium",
    "Bulgaria",
    "Denmark",
    "Greece",
    "Holland",
    "Norway",
    "Portugal",
    "Rumania",
    "Serbia",
    "Spain",
    "Sweden",
    "Tunis",
]


def _board(owned: dict[str, list[str]], *, without_units: tuple[str, ...] = ()) -> dict[str, Any]:
    """The 1901 opening position with the supply centers reassigned to ``owned``.

    Units standing on the listed locations are removed, so no unit sits on a center another power
    now owns (it would take the center in Fall) and no power has more units than centers.
    """
    board = initialize_standard_game()
    board["supplyCenters"] = {power: owned.get(power, []) for power in sorted(POWERS)}
    board["units"] = [unit for unit in board["units"] if unit["location"] not in without_units]
    return board


def _game_end(run: GameRun) -> dict[str, Any]:
    (frame,) = run.frames_of("GAME_END")
    payload: dict[str, Any] = frame["payload"]
    return payload


def test_eighteen_supply_centers_end_the_game_as_a_solo_victory(deploy: Deploy) -> None:
    board = _board(
        {
            "FRANCE": [
                "Brest",
                "Marseilles",
                "Paris",
                "London",
                "Berlin",
                "Rome",
                *_NEUTRAL_CENTERS,
            ],
            "ENGLAND": ["Edinburgh", "Liverpool"],
            "GERMANY": ["Kiel", "Munich"],
            "ITALY": ["Naples", "Venice"],
            "RUSSIA": ["Moscow", "Sevastopol", "St. Petersburg", "Warsaw"],
            "AUSTRIA": ["Budapest", "Trieste", "Vienna"],
            "TURKEY": ["Ankara", "Constantinople", "Smyrna"],
        },
        without_units=("London Coast", "Berlin", "Rome"),
    )

    # maxGameTurns is 1, so the turn limit is reached at the same Winter: the solo victory wins.
    run = deploy({"startingBoard": board}).play(SHORT_GAME)

    assert run.status == "SUCCEEDED", run.execution.get("cause")
    game_end = _game_end(run)
    assert game_end["reason"] == "SOLO_VICTORY"
    assert game_end["winners"] == ["FRANCE"]
    assert game_end["standings"][0] == {"power": "FRANCE", "supplyCenters": 18}
    states = run.states_entered()
    assert "MarkSoloVictory" in states
    assert "MarkTurnLimit" not in states
    assert states[-1] == "WriteGameEnd"
    assert not run.frames_of("ELIMINATION")
    app_view = run.frames_of("BOARD_STATE")[-1]["payload"]["supplyCenters"]
    assert len(app_view["FRANCE"]) == 18


def test_an_eliminated_power_leaves_the_game_and_negotiation_no_longer_waits_for_it(
    deploy: Deploy,
) -> None:
    # GERMANY holds no center and no unit, so it is eliminated when 1901's Winter is adjudicated.
    board = _board(
        {
            "FRANCE": ["Brest", "Marseilles", "Paris", "Berlin", "Kiel", "Munich"],
            "ENGLAND": ["Edinburgh", "Liverpool", "London"],
            "ITALY": ["Naples", "Rome", "Venice"],
            "RUSSIA": ["Moscow", "Sevastopol", "St. Petersburg", "Warsaw"],
            "AUSTRIA": ["Budapest", "Trieste", "Vienna"],
            "TURKEY": ["Ankara", "Constantinople", "Smyrna"],
        },
        without_units=("Berlin", "Kiel Coast", "Munich"),
    )

    run = deploy({"startingBoard": board}).play(_config(maxGameTurns=2, maxNegotiationRounds=3))

    _assert_ended_naturally(run)
    (elimination,) = run.frames_of("ELIMINATION")
    assert elimination["phase"] == "1901-WINTER-ADJUSTMENT"
    assert elimination["payload"] == {"powers": ["GERMANY"]}
    assert "MarkSoloVictory" not in run.states_entered()
    # Seven powers play 1901; six play 1902, and the shorter roster still ends each negotiation
    # after its first round instead of waiting on the missing seventh slot.
    for year, powers in ((1901, POWERS), (1902, POWERS - {"GERMANY"})):
        for season in ("SPRING", "FALL"):
            ready = [
                frame["payload"]
                for frame in run.frames_of("NEGOTIATION_READY")
                if frame["phase"] == f"{year}-{season}-MOVEMENT"
            ]
            assert {payload["power"] for payload in ready} == powers
            assert {payload["round"] for payload in ready} == {1}
    submitted_1902 = {
        frame["payload"]["power"]
        for frame in run.frames_of("ORDER_SUBMITTED")
        if frame["phase"].startswith("1902-")
    }
    assert submitted_1902 == POWERS - {"GERMANY"}
    assert {s["power"]: s["supplyCenters"] for s in _game_end(run)["standings"]}["GERMANY"] == 0


def test_the_last_power_with_supply_centers_wins_before_the_turn_limit(deploy: Deploy) -> None:
    board = _board(
        {"FRANCE": ["Brest", "Marseilles", "Paris"]},
        without_units=tuple(
            unit["location"]
            for unit in initialize_standard_game()["units"]
            if unit["power"] != "FRANCE"
        ),
    )

    run = deploy({"startingBoard": board}).play(_config(maxGameTurns=3))

    assert run.status == "SUCCEEDED", run.execution.get("cause")
    (elimination,) = run.frames_of("ELIMINATION")
    assert elimination["payload"] == {"powers": sorted(POWERS - {"FRANCE"})}
    game_end = _game_end(run)
    assert game_end["reason"] == "LAST_POWER_STANDING"
    assert game_end["winners"] == ["FRANCE"]
    states = run.states_entered()
    assert "MarkLastPowerStanding" in states
    assert "IncrementTurn" not in states
    assert run.frames[-1]["type"] == "GAME_END"
    assert run.frames[-1]["phase"] == "1902-SPRING-MOVEMENT"


def _get_game(app: EmulatedApp, run: GameRun) -> dict[str, Any]:
    response = app.call_api(
        "api.get_game.lambda_handler",
        api_event(groups="GameViewers", path_parameters={"gameId": run.game_id}),
    )
    assert response["statusCode"] == 200
    game: dict[str, Any] = json.loads(response["body"])
    return game


def test_a_manual_abort_ends_the_transcript_and_sets_the_aborted_status(deploy: Deploy) -> None:
    # The emulator hides an execution until it has finished, so a live one cannot be stopped:
    # the game is seeded as RUNNING without an execution, as just after `create_game` writes it.
    app = deploy()
    game_id = str(uuid.uuid4())
    boto3.resource("dynamodb").Table(app.tables["Games"]).put_item(
        Item={
            "PK": f"GAME#{game_id}",
            "SK": "META",
            "recordType": "GAME",
            "resolvedConfig": {},
            "status": "RUNNING",
            "createdAt": datetime.now(UTC).isoformat(),
            "createdBy": "emulator-test-user",
            "totalSpendUsd": 0,
        }
    )
    run = GameRun(game_id=game_id, create_response={})

    def abort() -> dict[str, Any]:
        return app.call_api(
            "api.abort_game.lambda_handler",
            api_event(groups="GameCreators", path_parameters={"gameId": game_id}),
        )

    response = abort()
    assert response["statusCode"] == 200
    assert json.loads(response["body"]) == {"gameId": game_id, "status": "ABORTED"}

    app.refresh(run)
    (aborted,) = run.frames
    assert aborted["type"] == "ABORTED"
    assert aborted["payload"] == {"reason": "Manually aborted via API."}
    assert run.meta["status"] == "ABORTED"
    assert run.meta["stats"]["endReason"] == "ABORTED"
    assert _get_game(app, run)["status"] == "ABORTED"
    assert abort()["statusCode"] == 409


def test_get_game_reconciles_an_execution_that_failed_to_the_failed_status(
    deploy: Deploy,
) -> None:
    # A META item without a budget makes CheckSpend raise, and nothing catches that.
    app = deploy({"corruptMeta": {"resolvedConfig": "corrupt"}})
    run = app.play(SHORT_GAME)

    assert run.status == "FAILED"
    assert run.states_entered()[-1] == "CheckSpend"
    assert not run.frames_of("GAME_END")
    # The state machine never writes the status back; the stored one is stale until it is read.
    assert run.meta["status"] == "RUNNING"
    assert _get_game(app, run)["status"] == "FAILED"
    app.refresh(run)
    assert run.meta["status"] == "FAILED"


def test_the_budget_stop_takes_precedence_over_a_solo_victory_at_year_end(
    deploy: Deploy,
) -> None:
    board = _board(
        {
            "FRANCE": [
                "Brest",
                "Marseilles",
                "Paris",
                "London",
                "Berlin",
                "Rome",
                *_NEUTRAL_CENTERS,
            ],
            "ENGLAND": ["Edinburgh", "Liverpool"],
            "GERMANY": ["Kiel", "Munich"],
            "ITALY": ["Naples", "Venice"],
            "RUSSIA": ["Moscow", "Sevastopol", "St. Petersburg", "Warsaw"],
            "AUSTRIA": ["Budapest", "Trieste", "Vienna"],
            "TURKEY": ["Ankara", "Constantinople", "Smyrna"],
        },
        without_units=("London Coast", "Berlin", "Rome"),
    )

    # Orders turns cost nothing, so the Spring check passes; only the Winter builds turn (FRANCE
    # owes builds with 18 centers) pushes the spend over the limit. Fall goes straight to the
    # builds, so the next check is the year-end one.
    run = deploy({"startingBoard": board, "spendUsdPerBuildsTurn": 6.0}).play(
        {**SHORT_GAME, "budget": {"maxSpendUsd": 5.0}}
    )

    assert run.status == "SUCCEEDED", run.execution.get("cause")
    states = run.states_entered()
    assert states[-1] == "BudgetStopped"
    assert states.count("CheckSpend") == 2
    assert "CheckWinCondition" not in states
    assert not run.frames_of("GAME_END")
    (stopped,) = run.frames_of("BUDGET_STOPPED")
    assert stopped["payload"]["totalSpendUsd"] > stopped["payload"]["maxSpendUsd"] == 5
    assert run.meta["status"] == "BUDGET_STOPPED"


def test_a_failing_immobility_check_fails_open_and_the_game_goes_on(deploy: Deploy) -> None:
    every_stage = {stage: ["FRANCE"] for stage in ("NEGOTIATION", "ORDERS", "DIARY")}
    # A malformed `immobility` item makes the check raise. FRANCE would otherwise be aborted.
    run = deploy({"fail": every_stage, "corruptMeta": {"immobility": "corrupt"}}).play(
        _config(maxImmobilizedSeasons=1)
    )

    _assert_ended_naturally(run)
    assert "ContinueAfterImmobilizedCheckSeason" not in run.states_entered()
    assert not run.frames_of("GAME_ABORTED")
    assert any(
        event["type"] == "LambdaFunctionFailed"
        and "immobilized_check" in event["lambdaFunctionFailedEventDetails"]["cause"]
        for event in run.history
    )


def test_immobility_check_is_disabled_by_a_limit_of_zero(deploy: Deploy) -> None:
    every_stage = {stage: ["FRANCE"] for stage in ("NEGOTIATION", "ORDERS", "DIARY")}
    run = deploy({"fail": every_stage}).play(_config(maxImmobilizedSeasons=0))

    _assert_ended_naturally(run)
    assert "ContinueAfterImmobilizedCheckSeason" in run.states_entered()
    assert not run.frames_of("GAME_ABORTED")
    assert "immobility" not in run.meta


def test_a_higher_immobility_limit_aborts_after_that_many_consecutive_seasons(
    deploy: Deploy,
) -> None:
    every_stage = {stage: ["FRANCE"] for stage in ("NEGOTIATION", "ORDERS", "DIARY")}
    run = deploy({"fail": every_stage}).play(_config(maxGameTurns=2, maxImmobilizedSeasons=2))

    assert run.status == "SUCCEEDED", run.execution.get("cause")
    states = run.states_entered()
    assert states[-1] == "GameAborted"
    # Spring leaves FRANCE at one immobilized season (below the limit); Fall makes it two.
    assert states.count("ContinueAfterImmobilizedCheckSeason") == 2
    assert not run.frames_of("GAME_END")
    (aborted,) = run.frames_of("GAME_ABORTED")
    assert aborted["payload"]["reason"] == "IMMOBILIZED_POWER"
    assert aborted["payload"]["power"] == "FRANCE"
    assert aborted["payload"]["consecutiveSeasons"] == 2
    assert aborted["payload"]["maxImmobilizedSeasons"] == 2
    assert run.meta["status"] == "ABORTED"
