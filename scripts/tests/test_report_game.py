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


def test_build_report_summarizes_successful_move_and_bounce() -> None:
    resolved_board = {
        "type": "BOARD_STATE",
        "payload": {
            "phase": "1901-FALL-MOVEMENT",
            "units": [
                {"power": "FRANCE", "type": "ARMY", "location": "Burgundy"},
                {"power": "FRANCE", "type": "ARMY", "location": "Marseilles"},
                {"power": "GERMANY", "type": "ARMY", "location": "Munich"},
            ],
            "supplyCenters": {"FRANCE": ["Paris", "Marseilles", "Brest"], "GERMANY": ["Munich"]},
            "dislodged": [],
        },
    }
    frames = [
        _INITIAL_BOARD,
        {
            "type": "ORDER_SUBMITTED",
            "payload": {
                "power": "FRANCE",
                "orders": [
                    {"type": "MOVE", "location": "Paris", "destination": "Burgundy"},
                    {"type": "HOLD", "location": "Marseilles"},
                ],
            },
        },
        {
            "type": "ORDER_SUBMITTED",
            "payload": {
                "power": "GERMANY",
                "orders": [{"type": "MOVE", "location": "Munich", "destination": "Burgundy"}],
            },
        },
        resolved_board,
    ]

    report = build_report(frames)

    assert "FRANCE: A Paris -> Burgundy (succeeded)" in report
    assert "FRANCE: A Marseilles Hold (held)" in report
    assert "GERMANY: A Munich -> Burgundy (bounced, holds at Munich)" in report


def test_build_report_summarizes_dislodgement_with_retreat_options() -> None:
    resolved_board = {
        "type": "BOARD_STATE",
        "payload": {
            "phase": "1901-FALL-MOVEMENT",
            "units": [{"power": "GERMANY", "type": "ARMY", "location": "Burgundy"}],
            "supplyCenters": {"FRANCE": [], "GERMANY": ["Munich"]},
            "dislodged": [
                {
                    "power": "FRANCE",
                    "type": "ARMY",
                    "location": "Paris",
                    "retreatOptions": ["Brest", "Picardy"],
                }
            ],
        },
    }
    frames = [
        _INITIAL_BOARD,
        {
            "type": "ORDER_SUBMITTED",
            "payload": {"power": "FRANCE", "orders": [{"type": "HOLD", "location": "Paris"}]},
        },
        {
            "type": "ORDER_SUBMITTED",
            "payload": {
                "power": "GERMANY",
                "orders": [{"type": "MOVE", "location": "Munich", "destination": "Burgundy"}],
            },
        },
        resolved_board,
    ]

    report = build_report(frames)

    assert "FRANCE: A Paris Hold (DISLODGED (retreat to: Brest, Picardy))" in report
    assert "GERMANY: A Munich -> Burgundy (succeeded)" in report


def test_build_report_matches_single_coast_fleet_destination_suffix() -> None:
    initial_board = {
        "type": "BOARD_STATE",
        "payload": {
            "phase": "1901-SPRING-MOVEMENT",
            "units": [{"power": "AUSTRIA", "type": "FLEET", "location": "Trieste Coast"}],
            "supplyCenters": {"AUSTRIA": ["Trieste"]},
            "dislodged": [],
        },
    }
    resolved_board = {
        "type": "BOARD_STATE",
        "payload": {
            "phase": "1901-FALL-MOVEMENT",
            "units": [{"power": "AUSTRIA", "type": "FLEET", "location": "Albania Coast"}],
            "supplyCenters": {"AUSTRIA": ["Trieste"]},
            "dislodged": [],
        },
    }
    frames = [
        initial_board,
        {
            "type": "ORDER_SUBMITTED",
            "payload": {
                "power": "AUSTRIA",
                "orders": [{"type": "MOVE", "location": "Trieste Coast", "destination": "Albania"}],
            },
        },
        resolved_board,
    ]

    report = build_report(frames)

    assert "AUSTRIA: F Trieste Coast -> Albania (succeeded)" in report


def test_build_report_summarizes_successful_build() -> None:
    initial_board = {
        "type": "BOARD_STATE",
        "payload": {
            "phase": "1901-WINTER-ADJUSTMENT",
            "units": [{"power": "TURKEY", "type": "FLEET", "location": "Ankara Coast"}],
            "supplyCenters": {"TURKEY": ["Ankara", "Smyrna"]},
            "dislodged": [],
        },
    }
    resolved_board = {
        "type": "BOARD_STATE",
        "payload": {
            "phase": "1902-SPRING-MOVEMENT",
            "units": [
                {"power": "TURKEY", "type": "FLEET", "location": "Ankara Coast"},
                {"power": "TURKEY", "type": "ARMY", "location": "Smyrna"},
            ],
            "supplyCenters": {"TURKEY": ["Ankara", "Smyrna"]},
            "dislodged": [],
        },
    }
    frames = [
        initial_board,
        {
            "type": "ORDER_SUBMITTED",
            "payload": {
                "power": "TURKEY",
                "orders": [{"type": "BUILD", "location": "Smyrna", "unitType": "ARMY"}],
            },
        },
        resolved_board,
    ]

    report = build_report(frames)

    assert "TURKEY orders: Smyrna BUILD A" in report
    assert "TURKEY: A Smyrna BUILD (succeeded)" in report


def test_build_report_summarizes_retreat_success_and_disband() -> None:
    dislodged_board = {
        "type": "BOARD_STATE",
        "payload": {
            "phase": "1901-FALL-RETREATS",
            "units": [{"power": "GERMANY", "type": "ARMY", "location": "Burgundy"}],
            "supplyCenters": {"FRANCE": [], "GERMANY": ["Munich"]},
            "dislodged": [
                {
                    "power": "FRANCE",
                    "type": "ARMY",
                    "location": "Paris",
                    "retreatOptions": ["Brest", "Picardy"],
                }
            ],
        },
    }
    resolved_board = {
        "type": "BOARD_STATE",
        "payload": {
            "phase": "1902-SPRING-MOVEMENT",
            "units": [
                {"power": "FRANCE", "type": "ARMY", "location": "Brest"},
                {"power": "GERMANY", "type": "ARMY", "location": "Burgundy"},
            ],
            "supplyCenters": {"FRANCE": ["Brest"], "GERMANY": ["Munich"]},
            "dislodged": [],
        },
    }
    frames = [
        dislodged_board,
        {
            "type": "ORDER_SUBMITTED",
            "payload": {
                "power": "FRANCE",
                "orders": [{"type": "RETREAT", "location": "Paris", "destination": "Brest"}],
            },
        },
        resolved_board,
    ]

    report = build_report(frames)

    assert "FRANCE: A Paris -> Brest RETREAT (succeeded)" in report


def test_build_report_summarizes_disband() -> None:
    dislodged_board = {
        "type": "BOARD_STATE",
        "payload": {
            "phase": "1901-FALL-RETREATS",
            "units": [{"power": "GERMANY", "type": "ARMY", "location": "Burgundy"}],
            "supplyCenters": {"FRANCE": [], "GERMANY": ["Munich"]},
            "dislodged": [
                {"power": "FRANCE", "type": "ARMY", "location": "Paris", "retreatOptions": []}
            ],
        },
    }
    resolved_board = {
        "type": "BOARD_STATE",
        "payload": {
            "phase": "1902-SPRING-MOVEMENT",
            "units": [{"power": "GERMANY", "type": "ARMY", "location": "Burgundy"}],
            "supplyCenters": {"FRANCE": [], "GERMANY": ["Munich"]},
            "dislodged": [],
        },
    }
    frames = [
        dislodged_board,
        {
            "type": "ORDER_SUBMITTED",
            "payload": {"power": "FRANCE", "orders": [{"type": "DISBAND", "location": "Paris"}]},
        },
        resolved_board,
    ]

    report = build_report(frames)

    assert "FRANCE: A Paris DISBAND (succeeded)" in report


def test_build_report_summarizes_salvaged_retreat() -> None:
    dislodged_board = {
        "type": "BOARD_STATE",
        "payload": {
            "phase": "1901-FALL-RETREATS",
            "units": [{"power": "GERMANY", "type": "ARMY", "location": "Burgundy"}],
            "supplyCenters": {"FRANCE": [], "GERMANY": ["Munich"]},
            "dislodged": [
                {
                    "power": "FRANCE",
                    "type": "ARMY",
                    "location": "Paris",
                    "retreatOptions": ["Brest", "Picardy"],
                }
            ],
        },
    }
    resolved_board = {
        "type": "BOARD_STATE",
        "payload": {
            "phase": "1902-SPRING-MOVEMENT",
            "units": [
                {"power": "FRANCE", "type": "ARMY", "location": "Brest"},
                {"power": "GERMANY", "type": "ARMY", "location": "Burgundy"},
            ],
            "supplyCenters": {"FRANCE": ["Brest"], "GERMANY": ["Munich"]},
            "dislodged": [],
        },
    }
    frames = [
        dislodged_board,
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
        },
        resolved_board,
    ]

    report = build_report(frames)

    assert "FRANCE: A Paris -> Brest RETREAT (succeeded)" in report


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
                    {"order": {"type": "SUPPORT", "location": "Munich"}, "reason": "no source"}
                ],
            },
        },
    ]

    report = build_report(frames)

    assert "FRANCE owed 1 build(s) but every home supply center is occupied" in report
    assert "rejected: Munich Support None -> None" in report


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
    monkeypatch.setattr("scripts.report_game.boto3.resource", Mock(return_value=resource))

    frames = fetch_frames("FramesTableName", "game-123")

    assert [frame["SK"] for frame in frames] == ["1", "2", "3", "4"]
    resource.Table.assert_called_once_with("FramesTableName")
    assert [q.get("ExclusiveStartKey") for q in queries] == [None, {"SK": "2"}, {"SK": "3"}]
    assert all(q["ExpressionAttributeValues"] == {":pk": "GAME#game-123"} for q in queries)
