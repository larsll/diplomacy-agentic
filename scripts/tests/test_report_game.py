from typing import Any
from unittest.mock import Mock

import pytest

from scripts.report_game import build_report, fetch_frames

_INITIAL_BOARD = {
    "type": "BOARD_STATE",
    "payload": {
        "phase": "1901-SPRING-MOVEMENT",
        "units": [
            {"power": "FRANCE", "type": "ARMY", "location": "Paris"},
            {"power": "FRANCE", "type": "ARMY", "location": "Marseilles"},
            {"power": "GERMANY", "type": "ARMY", "location": "Munich"},
        ],
        "supplyCenters": {"FRANCE": ["Paris", "Marseilles", "Brest"], "GERMANY": ["Munich"]},
        "dislodged": [],
    },
}


def test_build_report_renders_board_units_and_supply_centers() -> None:
    report = build_report([_INITIAL_BOARD])

    assert "PHASE: 1901-SPRING-MOVEMENT" in report
    assert "FRANCE: A Paris, A Marseilles" in report
    assert "Supply centers: FRANCE=3, GERMANY=1" in report


def test_build_report_renders_messages_and_orders() -> None:
    frames = [
        _INITIAL_BOARD,
        {
            "type": "MESSAGE",
            "payload": {"from": "FRANCE", "to": "GERMANY", "body": "Let's ally."},
        },
        {
            "type": "ORDER_SUBMITTED",
            "payload": {
                "power": "FRANCE",
                "orders": [{"type": "MOVE", "location": "Paris", "destination": "Burgundy"}],
            },
        },
        {
            "type": "DEGRADED_EVENT",
            "payload": {
                "power": "GERMANY",
                "reason": "ILLEGAL_ORDER",
                "fallback": "HOLD",
                "detail": "bad order",
            },
        },
    ]

    report = build_report(frames)

    assert "[FRANCE -> GERMANY] Let's ally." in report
    assert "FRANCE orders: Paris -> Burgundy" in report
    assert "!! GERMANY degraded (ILLEGAL_ORDER), fallback=HOLD: bad order" in report


def test_build_report_renders_diary_entries() -> None:
    frames = [
        _INITIAL_BOARD,
        {
            "type": "DIARY_ENTRY",
            "payload": {
                "power": "FRANCE",
                "summary": "Secured Burgundy uncontested.",
                "plan": "Propose an alliance with GERMANY against ITALY.",
            },
        },
    ]

    report = build_report(frames)

    assert "[FRANCE diary] Secured Burgundy uncontested." in report
    assert "plan: Propose an alliance with GERMANY against ITALY." in report


def test_build_report_renders_narration() -> None:
    frames = [
        _INITIAL_BOARD,
        {
            "type": "NARRATION",
            "payload": {
                "overview": "All seven powers opened without contact.",
                "countries": [{"power": "ITALY", "note": "Squeezed on the Adriatic."}],
                "opportunities": ["Grab the Channel supply centers"],
                "summary": "A tense opening.",
            },
        },
    ]

    report = build_report(frames)

    assert "[narrator] All seven powers opened without contact." in report
    assert "ITALY: Squeezed on the Adriatic." in report
    assert "watch: Grab the Channel supply centers" in report


def test_build_report_renders_elimination_and_game_end() -> None:
    frames = [
        _INITIAL_BOARD,
        {"type": "ELIMINATION", "payload": {"powers": ["GERMANY"]}},
        {
            "type": "GAME_END",
            "payload": {
                "reason": "LAST_POWER_STANDING",
                "winners": ["FRANCE"],
                "standings": [
                    {"power": "FRANCE", "supplyCenters": 34},
                    {"power": "GERMANY", "supplyCenters": 0},
                ],
            },
        },
    ]

    report = build_report(frames)

    assert "!! ELIMINATED: GERMANY" in report
    assert (
        "-- GAME END (LAST_POWER_STANDING): winner(s) FRANCE -- "
        "final standings: FRANCE=34, GERMANY=0" in report
    )


def test_build_report_renders_budget_stop() -> None:
    report = build_report(
        [
            _INITIAL_BOARD,
            {
                "type": "BUDGET_STOPPED",
                "payload": {"totalSpendUsd": 0.11, "maxSpendUsd": 0.1},
            },
        ]
    )

    assert "-- BUDGET STOPPED ($0.11 of $0.1)" in report


def test_build_report_renders_immobilized_power_abort() -> None:
    report = build_report(
        [
            _INITIAL_BOARD,
            {
                "type": "GAME_ABORTED",
                "payload": {
                    "reason": "IMMOBILIZED_POWER",
                    "power": "FRANCE",
                    "season": "1901-SPRING",
                    "consecutiveSeasons": 1,
                },
            },
        ]
    )

    assert (
        "-- GAME ABORTED (IMMOBILIZED_POWER): FRANCE immobilized for 1 season(s), "
        "last 1901-SPRING" in report
    )


def _resolution(*outcomes: dict[str, Any]) -> dict[str, Any]:
    return {"type": "RESOLUTION", "payload": list(outcomes)}


def test_build_report_uses_the_engine_recorded_results_not_board_differences() -> None:
    # The board after a bounce looks like a move that never happened, and a move can also leave
    # the unit "present" at the destination; only the RESOLUTION frame knows what really happened.
    report = build_report(
        [
            _INITIAL_BOARD,
            _resolution(
                {
                    "power": "FRANCE",
                    "type": "MOVE",
                    "unitType": "ARMY",
                    "location": "Paris",
                    "destination": "Burgundy",
                    "result": "bounced, holds at Paris",
                },
                {
                    "power": "FRANCE",
                    "type": "HOLD",
                    "unitType": "ARMY",
                    "location": "Marseilles",
                    "result": "dislodged (retreat to: Gascony, Piedmont)",
                },
                {
                    "power": "GERMANY",
                    "type": "SUPPORT",
                    "unitType": "ARMY",
                    "location": "Munich",
                    "source": "Ruhr",
                    "destination": "Burgundy",
                    "result": "support cut",
                },
            ),
            {
                "type": "BOARD_STATE",
                "payload": {**_INITIAL_BOARD["payload"], "phase": "1901-FALL-MOVEMENT"},
            },
        ]
    )

    assert "-- Adjudication result --" in report
    assert "FRANCE: A Paris -> Burgundy (bounced, holds at Paris)" in report
    assert "FRANCE: A Marseilles Hold (dislodged (retreat to: Gascony, Piedmont))" in report
    assert "GERMANY: A Munich Support Ruhr -> Burgundy (support cut)" in report
    assert "succeeded" not in report


def test_build_report_renders_retreat_destinations_builds_and_waives() -> None:
    report = build_report(
        [
            _resolution(
                {
                    "power": "FRANCE",
                    "type": "RETREAT",
                    "unitType": "ARMY",
                    "location": "Paris",
                    "destination": "Brest",
                    "result": "succeeded",
                },
                {
                    "power": "FRANCE",
                    "type": "BUILD",
                    "unitType": "FLEET",
                    "location": "Brest",
                    "result": "succeeded",
                },
                {"power": "GERMANY", "type": "DISBAND", "location": "Kiel", "result": "disbanded"},
                {"power": "TURKEY", "type": "WAIVE", "count": 2, "result": "blocked"},
            )
        ]
    )

    assert "FRANCE: A Paris -> Brest RETREAT (succeeded)" in report
    assert "FRANCE: Brest BUILD F (succeeded)" in report
    assert "GERMANY: Kiel DISBAND (disbanded)" in report
    assert "TURKEY: WAIVE x2 (blocked)" in report


def test_build_report_renders_a_manual_abort() -> None:
    report = build_report(
        [_INITIAL_BOARD, {"type": "ABORTED", "payload": {"reason": "Manually aborted via API."}}]
    )

    assert "-- GAME ABORTED: Manually aborted via API." in report


def test_build_report_lists_salvaged_orders_without_a_resolution() -> None:
    report = build_report(
        [
            {
                "type": "DEGRADED_EVENT",
                "payload": {
                    "power": "FRANCE",
                    "reason": "ILLEGAL_ORDER",
                    "fallback": "SALVAGE",
                    "stage": "retreats",
                    "orders": [{"type": "RETREAT", "location": "Paris", "destination": "Brest"}],
                    "rejected": [],
                },
            }
        ]
    )

    assert "FRANCE salvaged orders (retreats): Paris -> Brest RETREAT" in report


def test_build_report_notes_blocked_builds_and_tolerates_malformed_rejected_support() -> None:
    frames = [
        _INITIAL_BOARD,
        {
            "type": "ORDER_SUBMITTED",
            "payload": {
                "power": "FRANCE",
                "orders": [],
                "blockedReason": "NO_FREE_HOME_CENTER",
                "requiredCount": 1,
            },
        },
        {
            "type": "DEGRADED_EVENT",
            "payload": {
                "power": "GERMANY",
                "fallback": "SALVAGE",
                "orders": [],
                "rejected": [
                    {"order": {"type": "SUPPORT", "location": "Munich"}, "reason": "no source"},
                    {"order": {"destination": "Paris"}, "reason": "no type"},
                    {"reason": "no order at all"},
                ],
            },
        },
    ]

    report = build_report(frames)

    assert "FRANCE owed 1 build(s) but every home supply center is occupied" in report
    assert "rejected: Munich Support None -> None" in report
    assert "rejected: ? ? \u2014 no type" in report
    assert "rejected: ? ? \u2014 no order at all" in report


def test_fetch_frames_follows_every_page_and_only_reads_the_requested_game(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queries: list[dict[str, Any]] = []
    pages = iter(
        [
            {"Items": [{"SK": "1"}, {"SK": "2"}], "LastEvaluatedKey": {"SK": "2"}},
            {"Items": [{"SK": "3"}], "LastEvaluatedKey": {"SK": "3"}},
            {"Items": [{"SK": "4"}]},
        ]
    )

    def query(**kwargs: Any) -> dict[str, Any]:
        queries.append(dict(kwargs))
        return next(pages)

    table = Mock()
    table.query.side_effect = query
    resource = Mock()
    resource.Table.return_value = table
    resource_factory = Mock(return_value=resource)
    monkeypatch.setattr("scripts.report_game.boto3.resource", resource_factory)

    frames = fetch_frames("FramesTableName", "game-123", "eu-west-1")

    assert [frame["SK"] for frame in frames] == ["1", "2", "3", "4"]
    resource_factory.assert_called_once_with("dynamodb", region_name="eu-west-1")
    resource.Table.assert_called_once_with("FramesTableName")
    assert [q.get("ExclusiveStartKey") for q in queries] == [None, {"SK": "2"}, {"SK": "3"}]
    assert all(q["ExpressionAttributeValues"] == {":pk": "GAME#game-123"} for q in queries)
