from typing import Any, cast

import pytest

from engine.adjudicator import (
    IllegalOrderError,
    adjudicate_adjustments,
    adjudicate_movement,
    adjudicate_retreats,
    available_build_locations,
    calculate_adjustment_counts,
    compute_standings,
    initialize_standard_game,
    lambda_handler,
    select_active_powers,
    select_adjustment_powers,
    select_retreat_powers,
    validate_adjustment_orders,
    validate_adjustment_orders_partial,
    validate_order,
    validate_orders,
    validate_orders_partial,
    validate_retreat_orders,
    validate_retreat_orders_partial,
)


def test_initialize_standard_game_has_all_starting_units() -> None:
    state = initialize_standard_game()

    assert state["map"] == "standard"
    assert state["phase"] == "1901-SPRING-MOVEMENT"
    assert len(state["units"]) == 22
    assert {unit["power"] for unit in state["units"]} == {
        "AUSTRIA",
        "ENGLAND",
        "FRANCE",
        "GERMANY",
        "ITALY",
        "RUSSIA",
        "TURKEY",
    }


def test_validate_order_rejects_illegal_move() -> None:
    state = initialize_standard_game()

    with pytest.raises(IllegalOrderError):
        validate_order(
            state,
            "ENGLAND",
            {"type": "MOVE", "location": "Liverpool", "destination": "Paris"},
        )


def test_validate_orders_accepts_a_legal_order_set() -> None:
    state = initialize_standard_game()

    validate_orders(
        state,
        "ENGLAND",
        [
            {"type": "MOVE", "location": "Liverpool", "destination": "Wales"},
            {"type": "HOLD", "location": "London Coast"},
        ],
    )


def test_validate_orders_rejects_an_illegal_order_in_the_set() -> None:
    state = initialize_standard_game()

    with pytest.raises(IllegalOrderError):
        validate_orders(
            state,
            "ENGLAND",
            [
                {"type": "HOLD", "location": "London Coast"},
                {"type": "MOVE", "location": "Liverpool", "destination": "Paris"},
            ],
        )


def test_validate_orders_rejects_duplicate_unit_orders() -> None:
    state = initialize_standard_game()
    order = {"type": "HOLD", "location": "Liverpool"}

    with pytest.raises(IllegalOrderError, match="Multiple orders"):
        validate_orders(state, "ENGLAND", [order, order])


def test_validate_orders_reports_which_units_a_power_actually_has() -> None:
    """An order for a location the power doesn't occupy should name its real units."""
    state = initialize_standard_game()

    with pytest.raises(IllegalOrderError, match="GERMANY has no unit at 'Vienna'.*Berlin"):
        validate_orders(
            state,
            "GERMANY",
            [{"type": "MOVE", "location": "Vienna", "destination": "Bohemia"}],
        )


@pytest.mark.parametrize(
    "location", ["FLEET/Edinburgh", "Fleet at Edinburgh", "FLEET at Edinburgh"]
)
def test_validate_orders_explains_a_unit_type_prefixed_location(location: str) -> None:
    state = initialize_standard_game()

    with pytest.raises(IllegalOrderError, match="territory name alone, 'Edinburgh'"):
        validate_orders(state, "ENGLAND", [{"type": "HOLD", "location": location}])


def test_validate_orders_reports_the_non_adjacent_destination_and_real_neighbors() -> None:
    state = initialize_standard_game()

    with pytest.raises(IllegalOrderError, match="'Paris' is not adjacent to 'Liverpool'.*Wales"):
        validate_orders(
            state,
            "ENGLAND",
            [{"type": "MOVE", "location": "Liverpool", "destination": "Paris"}],
        )


def test_validate_orders_rejects_a_build_type_submitted_during_movement() -> None:
    """Order types valid only in other phases should say so, not 'targeting None'."""
    state = initialize_standard_game()

    with pytest.raises(
        IllegalOrderError, match="'DISBAND' is not a valid order type during the movement phase"
    ):
        validate_orders(state, "AUSTRIA", [{"type": "DISBAND", "location": "Vienna"}])


def test_validate_orders_reports_when_the_supported_unit_cannot_reach_the_destination() -> None:
    state = initialize_standard_game()

    with pytest.raises(IllegalOrderError, match="cannot be supported into 'Bohemia'"):
        validate_orders(
            state,
            "AUSTRIA",
            [
                {
                    "type": "SUPPORT",
                    "location": "Vienna",
                    "source": "Budapest",
                    "destination": "Bohemia",
                }
            ],
        )


def _german_state_with_fleets_near_holland(holland_fleet: bool = False) -> dict[str, object]:
    units = [
        {"power": "GERMANY", "type": "ARMY", "location": "Belgium"},
        {"power": "GERMANY", "type": "FLEET", "location": "Helgoland Bight"},
        {"power": "GERMANY", "type": "ARMY", "location": "Ruhr"},
    ]
    if holland_fleet:
        units.append({"power": "GERMANY", "type": "FLEET", "location": "Holland Coast"})
    return {**initialize_standard_game(), "units": units}


def test_validate_orders_accepts_a_fleet_support_into_a_bare_single_coast_name() -> None:
    # Issue #115: the same bare name is already accepted for the fleet's own MOVE.
    validate_orders(
        _german_state_with_fleets_near_holland(),
        "GERMANY",
        [
            {
                "type": "SUPPORT",
                "location": "Belgium",
                "source": "Helgoland Bight",
                "destination": "Holland",
            },
            {"type": "MOVE", "location": "Helgoland Bight", "destination": "Holland"},
        ],
    )


def test_validate_orders_accepts_a_support_hold_naming_a_fleet_by_its_bare_name() -> None:
    validate_orders(
        _german_state_with_fleets_near_holland(holland_fleet=True),
        "GERMANY",
        [
            {
                "type": "SUPPORT",
                "location": "Ruhr",
                "source": "Holland",
                "destination": "Holland",
            }
        ],
    )


def test_adjudicate_movement_gives_a_bare_name_fleet_support() -> None:
    result = adjudicate_movement(
        _german_state_with_fleets_near_holland(),
        {
            "GERMANY": [
                {
                    "type": "SUPPORT",
                    "location": "Belgium",
                    "source": "Helgoland Bight",
                    "destination": "Holland",
                },
                {"type": "MOVE", "location": "Helgoland Bight", "destination": "Holland"},
            ]
        },
    )

    support = next(o for o in result["orderOutcomes"] if o["type"] == "SUPPORT")
    assert support["result"] == "support given"
    assert {"power": "GERMANY", "type": "FLEET", "location": "Holland Coast"} in result["units"]


def test_validate_orders_still_rejects_an_army_support_into_a_single_coast_fleet_node() -> None:
    # Normalization only applies to a supported FLEET; an army still cannot enter the coast node.
    with pytest.raises(IllegalOrderError, match="cannot be supported into"):
        validate_orders(
            _german_state_with_fleets_near_holland(),
            "GERMANY",
            [
                {
                    "type": "SUPPORT",
                    "location": "Ruhr",
                    "source": "Belgium",
                    "destination": "Holland Coast",
                }
            ],
        )


def test_validate_orders_reports_when_the_supporting_unit_cannot_reach_the_destination() -> None:
    state = initialize_standard_game()

    with pytest.raises(
        IllegalOrderError, match="cannot support a move into 'Tyrolia'.*can only support"
    ):
        validate_orders(
            state,
            "AUSTRIA",
            [
                {
                    "type": "SUPPORT",
                    "location": "Budapest",
                    "source": "Vienna",
                    "destination": "Tyrolia",
                }
            ],
        )


def test_validate_order_accepts_a_fleet_move_into_a_bare_single_coast_territory() -> None:
    """Fleets should be able to move using the plain (non-'Coast'-suffixed) name of a
    single-coast land territory; the engine normalizes it to that territory's coast."""
    state = initialize_standard_game()

    validate_order(
        state,
        "AUSTRIA",
        {"type": "MOVE", "location": "Trieste Coast", "destination": "Albania"},
    )


def test_adjudicate_movement_defaults_omitted_units_to_hold() -> None:
    state = initialize_standard_game()

    result = adjudicate_movement(
        state,
        {"ENGLAND": [{"type": "MOVE", "location": "Liverpool", "destination": "Wales"}]},
    )

    assert len(result["units"]) == 22
    assert result["dislodged"] == []
    assert result["phase"] == "1901-FALL-MOVEMENT"
    assert {
        (unit["power"], unit["type"], unit["location"])
        for unit in result["units"]
        if unit["power"] == "ENGLAND"
    } == {
        ("ENGLAND", "FLEET", "Edinburgh Coast"),
        ("ENGLAND", "FLEET", "London Coast"),
        ("ENGLAND", "ARMY", "Wales"),
    }


def test_adjudicate_movement_rejects_duplicate_unit_orders() -> None:
    state = initialize_standard_game()
    order = {"type": "HOLD", "location": "Liverpool"}

    with pytest.raises(IllegalOrderError, match="Multiple orders"):
        adjudicate_movement(state, {"ENGLAND": [order, order]})


def test_adjudicate_movement_accepts_a_list_of_per_power_order_entries() -> None:
    state = initialize_standard_game()

    result = adjudicate_movement(
        state,
        [
            {
                "power": "ENGLAND",
                "orders": [{"type": "MOVE", "location": "Liverpool", "destination": "Wales"}],
            },
            {"power": "FRANCE", "orders": []},
        ],
    )

    assert ("ENGLAND", "ARMY", "Wales") in {
        (unit["power"], unit["type"], unit["location"]) for unit in result["units"]
    }


def test_adjudicate_movement_resolves_equal_strength_bounce() -> None:
    state = initialize_standard_game()

    result = adjudicate_movement(
        state,
        {
            "FRANCE": [{"type": "MOVE", "location": "Marseilles", "destination": "Burgundy"}],
            "GERMANY": [{"type": "MOVE", "location": "Munich", "destination": "Burgundy"}],
        },
    )

    occupied = {(unit["power"], unit["location"]) for unit in result["units"]}
    assert ("FRANCE", "Marseilles") in occupied
    assert ("GERMANY", "Munich") in occupied
    assert ("FRANCE", "Burgundy") not in occupied
    assert ("GERMANY", "Burgundy") not in occupied

    outcomes = {(o["power"], o["location"]): o["result"] for o in result["orderOutcomes"]}
    assert outcomes[("FRANCE", "Marseilles")] == "bounced, holds at Marseilles"
    assert outcomes[("GERMANY", "Munich")] == "bounced, holds at Munich"


def test_adjudicate_movement_reports_chained_moves_into_defaulted_friendly_holds_as_bounced() -> (
    None
):
    state = {
        **initialize_standard_game(),
        "units": [
            {"power": "GERMANY", "type": "ARMY", "location": "Bohemia"},
            {"power": "GERMANY", "type": "ARMY", "location": "Munich"},
            {"power": "GERMANY", "type": "ARMY", "location": "Berlin"},
        ],
    }

    result = adjudicate_movement(
        state,
        {
            "GERMANY": [
                {"type": "MOVE", "location": "Bohemia", "destination": "Munich"},
                {"type": "MOVE", "location": "Munich", "destination": "Berlin"},
            ]
        },
    )

    assert {(unit["power"], unit["type"], unit["location"]) for unit in result["units"]} == {
        ("GERMANY", "ARMY", "Bohemia"),
        ("GERMANY", "ARMY", "Munich"),
        ("GERMANY", "ARMY", "Berlin"),
    }
    outcomes = {(o["power"], o["location"]): o["result"] for o in result["orderOutcomes"]}
    assert outcomes[("GERMANY", "Bohemia")] == "bounced, holds at Bohemia"
    assert outcomes[("GERMANY", "Munich")] == "bounced, holds at Munich"


def test_adjudicate_movement_recomputes_supply_centers_entering_winter_adjustment() -> None:
    """A fleet occupying a coastal SC like Norway at Fall's end must count as owned as soon as
    the state transitions to WINTER-ADJUSTMENT, not only later inside adjudicate_adjustments -
    build-eligibility selection and the builds-phase prompt both read this field immediately."""
    state = initialize_standard_game()
    spring_result = adjudicate_movement(
        state,
        {
            "ENGLAND": [
                {"type": "MOVE", "location": "Edinburgh Coast", "destination": "Norwegian Sea"}
            ]
        },
    )
    assert spring_result["phase"] == "1901-FALL-MOVEMENT"

    fall_result = adjudicate_movement(
        spring_result,
        {"ENGLAND": [{"type": "MOVE", "location": "Norwegian Sea", "destination": "Norway"}]},
    )

    assert fall_result["phase"] == "1901-WINTER-ADJUSTMENT"
    assert "Norway" in fall_result["supplyCenters"]["ENGLAND"]


def test_adjudicate_movement_serializes_dislodgement_and_retreat_options() -> None:
    state = {
        **initialize_standard_game(),
        "units": [
            {"power": "FRANCE", "type": "ARMY", "location": "Burgundy"},
            {"power": "GERMANY", "type": "ARMY", "location": "Munich"},
            {"power": "GERMANY", "type": "ARMY", "location": "Ruhr"},
        ],
    }

    result = adjudicate_movement(
        state,
        {
            "GERMANY": [
                {"type": "MOVE", "location": "Munich", "destination": "Burgundy"},
                {
                    "type": "SUPPORT",
                    "location": "Ruhr",
                    "source": "Munich",
                    "destination": "Burgundy",
                },
            ]
        },
    )

    assert {unit["location"] for unit in result["units"]} == {"Burgundy", "Ruhr"}
    assert result["dislodged"] == [
        {
            "power": "FRANCE",
            "type": "ARMY",
            "location": "Burgundy",
            "retreatOptions": ["Belgium", "Gascony", "Marseilles", "Paris", "Picardy"],
        }
    ]
    assert result["phase"] == "1901-SPRING-RETREAT"

    outcomes = {(o["power"], o["location"]): o["result"] for o in result["orderOutcomes"]}
    assert outcomes[("GERMANY", "Munich")] == "succeeded"
    assert outcomes[("GERMANY", "Ruhr")] == "support given"


def test_adjudicate_movement_keeps_supported_territory_in_source() -> None:
    # Regression for issue #114: attribution lives in `attributedTo`, so a SUPPORT record's
    # `source` still names the supported unit's territory after adjudication.
    state = {
        **initialize_standard_game(),
        "units": [
            {"power": "FRANCE", "type": "ARMY", "location": "Burgundy"},
            {"power": "GERMANY", "type": "ARMY", "location": "Munich"},
            {"power": "GERMANY", "type": "ARMY", "location": "Ruhr"},
        ],
    }

    result = adjudicate_movement(
        state,
        {
            "GERMANY": [
                {"type": "MOVE", "location": "Munich", "destination": "Burgundy"},
                {
                    "type": "SUPPORT",
                    "location": "Ruhr",
                    "source": "Munich",
                    "destination": "Burgundy",
                },
            ]
        },
    )

    support = next(o for o in result["orderOutcomes"] if o["type"] == "SUPPORT")
    assert support["source"] == "Munich"
    assert support["destination"] == "Burgundy"
    assert support["attributedTo"] == "AGENT"
    assert "source" not in next(o for o in result["orderOutcomes"] if o["type"] == "MOVE")


def test_adjudicate_movement_stamps_unit_type_from_board() -> None:
    # Every movement record carries the ordered unit's type from the pre-move board,
    # whether the agent omitted it, supplied a wrong value, or the unit was defaulted to hold.
    state = {
        **initialize_standard_game(),
        "units": [
            {"power": "GERMANY", "type": "ARMY", "location": "Belgium"},
            {"power": "GERMANY", "type": "FLEET", "location": "Helgoland Bight"},
            {"power": "GERMANY", "type": "FLEET", "location": "Kiel Coast"},
        ],
    }

    result = adjudicate_movement(
        state,
        {
            "GERMANY": [
                {
                    "type": "SUPPORT",
                    "location": "Belgium",
                    "unitType": "FLEET",
                    "source": "Helgoland Bight",
                    "destination": "Holland Coast",
                },
                {"type": "MOVE", "location": "Helgoland Bight", "destination": "Holland"},
            ]
        },
    )

    records = {o["location"]: o for o in result["orderOutcomes"]}
    assert records["Belgium"]["unitType"] == "ARMY"
    assert records["Helgoland Bight"]["unitType"] == "FLEET"
    assert records["Kiel Coast"]["attributedTo"] == "SYSTEM_DEFAULT"
    assert records["Kiel Coast"]["unitType"] == "FLEET"


def test_adjudicate_movement_reports_cut_support() -> None:
    """A SUPPORT order whose supported move loses (or whose supporting unit is attacked from
    outside the supported move) should read as "support cut", not a generic "held"."""
    state = {
        **initialize_standard_game(),
        "units": [
            {"power": "FRANCE", "type": "ARMY", "location": "Burgundy"},
            {"power": "GERMANY", "type": "ARMY", "location": "Munich"},
            {"power": "GERMANY", "type": "ARMY", "location": "Ruhr"},
            {"power": "ENGLAND", "type": "ARMY", "location": "Belgium"},
        ],
    }

    result = adjudicate_movement(
        state,
        {
            "GERMANY": [
                {"type": "MOVE", "location": "Munich", "destination": "Burgundy"},
                {
                    "type": "SUPPORT",
                    "location": "Ruhr",
                    "source": "Munich",
                    "destination": "Burgundy",
                },
            ],
            "ENGLAND": [{"type": "MOVE", "location": "Belgium", "destination": "Ruhr"}],
        },
    )

    outcomes = {(o["power"], o["location"]): o["result"] for o in result["orderOutcomes"]}
    assert outcomes[("GERMANY", "Ruhr")] == "support cut"
    assert outcomes[("GERMANY", "Munich")] == "bounced, holds at Munich"


def test_adjudicate_movement_reports_convoy_outcomes() -> None:
    """CONVOY_TRANSPORT orders should distinguish a successful convoy from a disrupted one,
    rather than reporting a generic "held" either way."""
    state = {
        **initialize_standard_game(),
        "units": [
            {"power": "ENGLAND", "type": "ARMY", "location": "London"},
            {"power": "ENGLAND", "type": "FLEET", "location": "North Sea"},
        ],
    }

    result = adjudicate_movement(
        state,
        {
            "ENGLAND": [
                {
                    "type": "CONVOY_MOVE",
                    "location": "London",
                    "destination": "Holland",
                },
                {
                    "type": "CONVOY_TRANSPORT",
                    "location": "North Sea",
                    "source": "London",
                    "destination": "Holland",
                },
            ]
        },
    )

    outcomes = {(o["power"], o["location"]): o["result"] for o in result["orderOutcomes"]}
    assert outcomes[("ENGLAND", "London")] == "succeeded"
    assert outcomes[("ENGLAND", "North Sea")] == "convoy succeeded"


def test_adjudicate_retreats_moves_to_legal_destination() -> None:
    state = {
        **_state_with_dislodged_french_army(),
        "phase": "1901-SPRING-RETREAT",
    }

    result = adjudicate_retreats(
        state,
        {"FRANCE": [{"type": "RETREAT", "location": "Burgundy", "destination": "Paris"}]},
    )

    assert ("FRANCE", "Paris") in {(unit["power"], unit["location"]) for unit in result["units"]}
    assert result["dislodged"] == []
    assert result["phase"] == "1901-FALL-MOVEMENT"
    assert result["orderOutcomes"] == [
        {
            "type": "RETREAT",
            "location": "Burgundy",
            "destination": "Paris",
            "power": "FRANCE",
            "attributedTo": "AGENT",
            "result": "succeeded",
            "classification": "UNKNOWN",
        }
    ]


def test_adjudicate_retreats_keeps_the_movement_outcomes_as_earlier_outcomes() -> None:
    movement_outcomes = [{"type": "MOVE", "location": "Munich", "power": "GERMANY"}]
    state = {
        **_state_with_dislodged_french_army(),
        "phase": "1901-SPRING-RETREAT",
        "orderOutcomes": movement_outcomes,
    }

    result = adjudicate_retreats(
        state,
        {"FRANCE": [{"type": "RETREAT", "location": "Burgundy", "destination": "Paris"}]},
    )

    assert result["earlierOrderOutcomes"] == movement_outcomes
    assert [outcome["type"] for outcome in result["orderOutcomes"]] == ["RETREAT"]


def test_adjudicate_adjustments_accumulates_earlier_outcomes_for_the_season() -> None:
    state = {
        **initialize_standard_game(),
        "phase": "1901-WINTER-ADJUSTMENT",
        "units": [{"power": "GERMANY", "type": "ARMY", "location": "Munich"}],
        "earlierOrderOutcomes": [{"type": "MOVE", "power": "GERMANY"}],
        "orderOutcomes": [{"type": "RETREAT", "power": "FRANCE"}],
    }

    result = adjudicate_adjustments(state, {})

    assert [outcome["type"] for outcome in result["earlierOrderOutcomes"]] == ["MOVE", "RETREAT"]


def test_adjudicate_movement_starts_a_season_without_earlier_outcomes() -> None:
    state = {
        **initialize_standard_game(),
        "earlierOrderOutcomes": [{"type": "MOVE", "power": "GERMANY"}],
    }

    result = adjudicate_movement(state, {})

    assert "earlierOrderOutcomes" not in result


def test_adjudicate_retreats_recomputes_supply_centers_entering_winter_adjustment() -> None:
    """Same coverage as the movement-path test, but for a unit that captures a supply center by
    retreating into it at Fall's end rather than moving there directly."""
    state = {
        **initialize_standard_game(),
        "phase": "1901-FALL-RETREAT",
        "units": [{"power": "ENGLAND", "type": "ARMY", "location": "Yorkshire"}],
        "dislodged": [
            {
                "power": "ENGLAND",
                "type": "FLEET",
                "location": "North Sea",
                "retreatOptions": ["Norway Coast"],
            }
        ],
    }

    result = adjudicate_retreats(
        state,
        {"ENGLAND": [{"type": "RETREAT", "location": "North Sea", "destination": "Norway Coast"}]},
    )

    assert result["phase"] == "1901-WINTER-ADJUSTMENT"
    assert "Norway" in result["supplyCenters"]["ENGLAND"]


def test_adjudicate_retreats_rejects_illegal_destination() -> None:
    state = {
        **_state_with_dislodged_french_army(),
        "phase": "1901-SPRING-RETREAT",
    }

    with pytest.raises(IllegalOrderError):
        adjudicate_retreats(
            state,
            {"FRANCE": [{"type": "RETREAT", "location": "Burgundy", "destination": "Munich"}]},
        )


def test_adjudicate_retreats_defaults_omitted_order_to_disband() -> None:
    state = {
        **_state_with_dislodged_french_army(),
        "phase": "1901-FALL-RETREAT",
    }

    result = adjudicate_retreats(state, {})

    assert all(unit["power"] != "FRANCE" for unit in result["units"])
    assert result["dislodged"] == []
    assert result["phase"] == "1901-WINTER-ADJUSTMENT"


def test_adjudicate_retreats_disbands_units_on_destination_collision() -> None:
    state = {
        **initialize_standard_game(),
        "phase": "1901-SPRING-RETREAT",
        "units": [],
        "dislodged": [
            {
                "power": "FRANCE",
                "type": "ARMY",
                "location": "Burgundy",
                "retreatOptions": ["Gascony"],
            },
            {
                "power": "GERMANY",
                "type": "ARMY",
                "location": "Paris",
                "retreatOptions": ["Gascony"],
            },
        ],
    }

    result = adjudicate_retreats(
        state,
        {
            "FRANCE": [{"type": "RETREAT", "location": "Burgundy", "destination": "Gascony"}],
            "GERMANY": [{"type": "RETREAT", "location": "Paris", "destination": "Gascony"}],
        },
    )

    assert result["units"] == []


def test_adjudicate_adjustments_updates_ownership_and_builds_at_home_center() -> None:
    state = {
        **initialize_standard_game(),
        "phase": "1901-WINTER-ADJUSTMENT",
        "units": [
            {"power": "GERMANY", "type": "ARMY", "location": "Holland"},
            {"power": "GERMANY", "type": "ARMY", "location": "Munich"},
            {"power": "GERMANY", "type": "FLEET", "location": "Kiel Coast"},
        ],
    }

    result = adjudicate_adjustments(
        state,
        {"GERMANY": [{"type": "BUILD", "unitType": "ARMY", "location": "Berlin"}]},
    )

    assert result["supplyCenters"]["GERMANY"] == ["Berlin", "Holland", "Kiel", "Munich"]
    assert result["adjustmentCounts"]["GERMANY"] == 1
    assert result["phase"] == "1902-SPRING-MOVEMENT"
    assert ("GERMANY", "ARMY", "Berlin") in {
        (unit["power"], unit["type"], unit["location"]) for unit in result["units"]
    }
    assert result["orderOutcomes"] == [
        {
            "type": "BUILD",
            "unitType": "ARMY",
            "location": "Berlin",
            "power": "GERMANY",
            "attributedTo": "AGENT",
            "result": "succeeded",
            "classification": "UNKNOWN",
        }
    ]


def _russia_with_all_home_centers_occupied() -> dict[str, Any]:
    return {
        **initialize_standard_game(),
        "phase": "1901-WINTER-ADJUSTMENT",
        "units": [
            {"power": "RUSSIA", "type": "ARMY", "location": "Moscow"},
            {"power": "RUSSIA", "type": "ARMY", "location": "Warsaw"},
            {"power": "RUSSIA", "type": "ARMY", "location": "Sevastopol"},
            {"power": "RUSSIA", "type": "ARMY", "location": "St. Petersburg"},
        ],
        "supplyCenters": {
            **initialize_standard_game()["supplyCenters"],
            "RUSSIA": ["Moscow", "Sevastopol", "St. Petersburg", "Warsaw", "Sweden"],
        },
    }


def test_adjudicate_adjustments_reports_a_blocked_build_when_no_home_center_is_free() -> None:
    state = _russia_with_all_home_centers_occupied()
    assert available_build_locations(state, "RUSSIA") == []

    result = adjudicate_adjustments(state, {"RUSSIA": []})

    assert result["orderOutcomes"] == [
        {
            "type": "WAIVE",
            "power": "RUSSIA",
            "count": 1,
            "attributedTo": "SYSTEM_DEFAULT",
            "result": "blocked, no unoccupied home supply center",
            "classification": "UNKNOWN",
        }
    ]


def test_adjudicate_adjustments_reports_a_voluntarily_waived_build() -> None:
    state = {
        **initialize_standard_game(),
        "phase": "1901-WINTER-ADJUSTMENT",
        "units": [
            {"power": "GERMANY", "type": "ARMY", "location": "Holland"},
            {"power": "GERMANY", "type": "ARMY", "location": "Munich"},
            {"power": "GERMANY", "type": "FLEET", "location": "Kiel Coast"},
        ],
    }

    result = adjudicate_adjustments(state, {"GERMANY": []})

    assert result["orderOutcomes"] == [
        {
            "type": "WAIVE",
            "power": "GERMANY",
            "count": 1,
            "attributedTo": "AGENT",
            "result": "waived",
            "classification": "UNKNOWN",
        }
    ]


def test_adjudicate_adjustments_rejects_illegal_build_location() -> None:
    state = {
        **initialize_standard_game(),
        "phase": "1901-WINTER-ADJUSTMENT",
        "units": [
            {"power": "GERMANY", "type": "ARMY", "location": "Holland"},
            {"power": "GERMANY", "type": "ARMY", "location": "Munich"},
            {"power": "GERMANY", "type": "FLEET", "location": "Kiel Coast"},
        ],
    }

    with pytest.raises(IllegalOrderError):
        adjudicate_adjustments(
            state,
            {"GERMANY": [{"type": "BUILD", "unitType": "ARMY", "location": "Holland"}]},
        )


def test_adjudicate_adjustments_applies_deterministic_missing_disband() -> None:
    state = {
        **initialize_standard_game(),
        "phase": "1901-WINTER-ADJUSTMENT",
        "units": [
            {"power": "FRANCE", "type": "FLEET", "location": "Mid-Atlantic Ocean"},
            {"power": "FRANCE", "type": "ARMY", "location": "Paris"},
            {"power": "FRANCE", "type": "ARMY", "location": "Marseilles"},
        ],
        "supplyCenters": {
            **initialize_standard_game()["supplyCenters"],
            "FRANCE": ["Marseilles", "Paris"],
        },
    }

    result = adjudicate_adjustments(state, {})

    assert result["adjustmentCounts"]["FRANCE"] == -1
    assert {unit["location"] for unit in result["units"] if unit["power"] == "FRANCE"} == {
        "Mid-Atlantic Ocean",
        "Paris",
    }
    # The unit the rules removed is on record, attributed to the system and not to the agent.
    assert [o for o in result["orderOutcomes"] if o["power"] == "FRANCE"] == [
        {
            "type": "DISBAND",
            "location": "Marseilles",
            "power": "FRANCE",
            "attributedTo": "SYSTEM_DEFAULT",
            "result": "disbanded",
            "classification": "UNKNOWN",
        }
    ]


def _france_over_by_two() -> dict[str, Any]:
    return {
        **initialize_standard_game(),
        "phase": "1901-WINTER-ADJUSTMENT",
        "units": [
            {"power": "FRANCE", "type": "FLEET", "location": "Mid-Atlantic Ocean"},
            {"power": "FRANCE", "type": "ARMY", "location": "Burgundy"},
            {"power": "FRANCE", "type": "ARMY", "location": "Paris"},
            {"power": "FRANCE", "type": "ARMY", "location": "Marseilles"},
        ],
        "supplyCenters": {
            **initialize_standard_game()["supplyCenters"],
            "FRANCE": ["Marseilles", "Paris"],
        },
    }


def test_adjudicate_adjustments_records_only_the_shortfall_as_system_default() -> None:
    result = adjudicate_adjustments(
        _france_over_by_two(),
        {"FRANCE": [{"type": "DISBAND", "location": "Paris"}]},
    )

    records = [(o["location"], o["attributedTo"]) for o in result["orderOutcomes"]]
    # Paris was ordered; of the rest, pydip removes the alphabetically first.
    assert records == [("Paris", "AGENT"), ("Burgundy", "SYSTEM_DEFAULT")]
    assert {u["location"] for u in result["units"] if u["power"] == "FRANCE"} == {
        "Marseilles",
        "Mid-Atlantic Ocean",
    }


def test_adjudicate_adjustments_records_no_system_default_for_a_full_disband_sheet() -> None:
    result = adjudicate_adjustments(
        _france_over_by_two(),
        {
            "FRANCE": [
                {"type": "DISBAND", "location": "Paris"},
                {"type": "DISBAND", "location": "Burgundy"},
            ]
        },
    )

    assert {o["attributedTo"] for o in result["orderOutcomes"]} == {"AGENT"}


def test_validate_adjustment_orders_rejects_a_short_disband_sheet() -> None:
    state = _france_over_by_two()

    for orders in ([], [{"type": "DISBAND", "location": "Paris"}]):
        with pytest.raises(IllegalOrderError, match="must disband 2 unit"):
            validate_adjustment_orders(state, "FRANCE", orders)

    validate_adjustment_orders(
        state,
        "FRANCE",
        [{"type": "DISBAND", "location": "Paris"}, {"type": "DISBAND", "location": "Burgundy"}],
    )


def test_validate_adjustment_orders_still_allows_waiving_builds() -> None:
    state = {
        **initialize_standard_game(),
        "phase": "1901-WINTER-ADJUSTMENT",
        "units": [{"power": "FRANCE", "type": "ARMY", "location": "Paris"}],
        "supplyCenters": {
            **initialize_standard_game()["supplyCenters"],
            "FRANCE": ["Marseilles", "Paris", "Brest"],
        },
    }

    validate_adjustment_orders(state, "FRANCE", [])


def _state_with_dislodged_french_army() -> dict[str, object]:
    return {
        **initialize_standard_game(),
        "units": [{"power": "GERMANY", "type": "ARMY", "location": "Burgundy"}],
        "dislodged": [
            {
                "power": "FRANCE",
                "type": "ARMY",
                "location": "Burgundy",
                "retreatOptions": ["Gascony", "Paris"],
            }
        ],
    }


def test_select_retreat_powers_returns_only_dislodged_powers() -> None:
    state = _state_with_dislodged_french_army()
    runtimes = [{"power": "FRANCE", "runtimeArn": "fr"}, {"power": "GERMANY", "runtimeArn": "de"}]

    assert select_retreat_powers(state, runtimes) == [{"power": "FRANCE", "runtimeArn": "fr"}]


def test_select_active_powers_keeps_runtimes_with_supply_centers() -> None:
    state = {**initialize_standard_game(), "supplyCenters": {"FRANCE": ["Paris"], "GERMANY": []}}
    runtimes = [{"power": "FRANCE", "runtimeArn": "fr"}, {"power": "GERMANY", "runtimeArn": "de"}]

    result = select_active_powers(state, runtimes)

    assert result == {
        "items": [{"power": "FRANCE", "runtimeArn": "fr"}],
        "eliminated": ["GERMANY"],
        "soloWinner": "FRANCE",
    }


def test_select_active_powers_reports_no_eliminations_when_all_hold_centers() -> None:
    state = {
        **initialize_standard_game(),
        "supplyCenters": {"FRANCE": ["Paris"], "GERMANY": ["Berlin"]},
    }
    runtimes = [{"power": "FRANCE", "runtimeArn": "fr"}, {"power": "GERMANY", "runtimeArn": "de"}]

    assert select_active_powers(state, runtimes) == {"items": runtimes, "eliminated": []}


def test_compute_standings_ranks_powers_by_supply_center_count() -> None:
    state = {
        **initialize_standard_game(),
        "supplyCenters": {
            "AUSTRIA": [],
            "ENGLAND": ["London", "Edinburgh"],
            "FRANCE": ["Paris"],
            "GERMANY": [],
            "ITALY": [],
            "RUSSIA": [],
            "TURKEY": [],
        },
    }

    result = compute_standings(state)

    assert result["standings"][0] == {"power": "ENGLAND", "supplyCenters": 2}
    assert result["winners"] == ["ENGLAND"]


def test_compute_standings_reports_joint_winners_on_a_tie() -> None:
    state = {
        **initialize_standard_game(),
        "supplyCenters": {
            "AUSTRIA": ["Vienna"],
            "ENGLAND": ["London"],
            "FRANCE": [],
            "GERMANY": [],
            "ITALY": [],
            "RUSSIA": [],
            "TURKEY": [],
        },
    }

    assert compute_standings(state)["winners"] == ["AUSTRIA", "ENGLAND"]


def test_validate_retreat_orders_accepts_a_legal_retreat() -> None:
    state = _state_with_dislodged_french_army()

    validate_retreat_orders(
        state, "FRANCE", [{"type": "RETREAT", "location": "Burgundy", "destination": "Gascony"}]
    )


def test_validate_retreat_orders_rejects_an_illegal_destination() -> None:
    state = _state_with_dislodged_french_army()

    with pytest.raises(IllegalOrderError):
        validate_retreat_orders(
            state,
            "FRANCE",
            [{"type": "RETREAT", "location": "Burgundy", "destination": "Munich"}],
        )


def test_validate_retreat_orders_rejects_duplicate_unit_orders() -> None:
    state = _state_with_dislodged_french_army()
    order = {"type": "DISBAND", "location": "Burgundy"}

    with pytest.raises(IllegalOrderError, match="Multiple retreat orders"):
        validate_retreat_orders(state, "FRANCE", [order, order])


def _state_requiring_one_german_build() -> dict[str, object]:
    base = initialize_standard_game()
    return {
        **base,
        "phase": "1901-WINTER-ADJUSTMENT",
        "units": [
            unit
            for unit in cast(list[dict[str, object]], base["units"])
            if not (unit["power"] == "GERMANY" and unit["location"] == "Berlin")
        ],
    }


def test_calculate_adjustment_counts_reports_pending_build() -> None:
    counts = calculate_adjustment_counts(_state_requiring_one_german_build())

    assert counts["GERMANY"] == 1


def test_select_adjustment_powers_only_returns_powers_that_must_act() -> None:
    state = _state_requiring_one_german_build()
    runtimes = [{"power": "GERMANY", "runtimeArn": "de"}, {"power": "FRANCE", "runtimeArn": "fr"}]

    assert select_adjustment_powers(state, runtimes) == [
        {
            "power": "GERMANY",
            "runtimeArn": "de",
            "requiredCount": 1,
            "availableBuildLocations": [
                {"territory": "Berlin", "army": "Berlin", "fleet": ["Berlin Coast"]}
            ],
        }
    ]


def test_select_adjustment_powers_omits_locations_for_powers_that_must_disband() -> None:
    state = {
        **initialize_standard_game(),
        "phase": "1901-WINTER-ADJUSTMENT",
        "units": [
            {"power": "FRANCE", "type": "FLEET", "location": "Mid-Atlantic Ocean"},
            {"power": "FRANCE", "type": "ARMY", "location": "Paris"},
            {"power": "FRANCE", "type": "ARMY", "location": "Marseilles"},
        ],
        "supplyCenters": {
            **initialize_standard_game()["supplyCenters"],
            "FRANCE": ["Marseilles", "Paris"],
        },
    }
    runtimes = [{"power": "FRANCE", "runtimeArn": "fr"}]

    assert select_adjustment_powers(state, runtimes) == [
        {"power": "FRANCE", "runtimeArn": "fr", "requiredCount": -1, "availableBuildLocations": []}
    ]


def test_available_build_locations_excludes_occupied_home_centers() -> None:
    state = {
        **initialize_standard_game(),
        "phase": "1901-WINTER-ADJUSTMENT",
        "units": [
            {"power": "FRANCE", "type": "FLEET", "location": "Brest Coast"},
            {"power": "FRANCE", "type": "ARMY", "location": "Marseilles"},
            {"power": "FRANCE", "type": "ARMY", "location": "Portugal"},
        ],
        "supplyCenters": {
            **initialize_standard_game()["supplyCenters"],
            "FRANCE": ["Brest", "Marseilles", "Paris", "Portugal"],
        },
    }

    assert available_build_locations(state, "FRANCE") == [{"territory": "Paris", "army": "Paris"}]


def test_available_build_locations_lists_multiple_coasts_for_divided_home_centers() -> None:
    state = {
        **initialize_standard_game(),
        "phase": "1901-WINTER-ADJUSTMENT",
        "units": [
            {"power": "RUSSIA", "type": "ARMY", "location": "Moscow"},
            {"power": "RUSSIA", "type": "ARMY", "location": "Warsaw"},
            {"power": "RUSSIA", "type": "FLEET", "location": "Sevastopol Coast"},
        ],
    }

    assert available_build_locations(state, "RUSSIA") == [
        {
            "territory": "St. Petersburg",
            "army": "St. Petersburg",
            "fleet": ["St. Petersburg North Coast", "St. Petersburg South Coast"],
        }
    ]


def test_validate_adjustment_orders_accepts_a_legal_build() -> None:
    state = _state_requiring_one_german_build()

    validate_adjustment_orders(
        state, "GERMANY", [{"type": "BUILD", "unitType": "ARMY", "location": "Berlin"}]
    )


def test_validate_adjustment_orders_reports_an_occupied_build_location() -> None:
    """Building where a unit of your own already stands should say so, not just 'illegal'."""
    base = initialize_standard_game()
    state = {
        **base,
        "phase": "1901-WINTER-ADJUSTMENT",
        "supplyCenters": {
            **base["supplyCenters"],
            "GERMANY": [*base["supplyCenters"]["GERMANY"], "Holland"],
        },
    }

    with pytest.raises(IllegalOrderError, match="already has a unit at 'Berlin'"):
        validate_adjustment_orders(
            state, "GERMANY", [{"type": "BUILD", "unitType": "ARMY", "location": "Berlin"}]
        )


def test_validate_adjustment_orders_reports_a_missing_or_invalid_unit_type() -> None:
    """A malformed/missing 'unitType' should say so, not fall through to the generic message."""
    state = _state_requiring_one_german_build()

    with pytest.raises(IllegalOrderError, match="invalid 'unitType'"):
        validate_adjustment_orders(state, "GERMANY", [{"type": "BUILD", "location": "Berlin"}])


def test_validate_adjustment_orders_names_the_coast_for_a_fleet_built_on_land() -> None:
    # Game bb70db6d: gemma-4-26b built FLEET at bare 'London'/'Edinburgh' on every retry.
    state = _state_requiring_one_german_build()

    with pytest.raises(IllegalOrderError, match="location='Berlin Coast'"):
        validate_adjustment_orders(
            state, "GERMANY", [{"type": "BUILD", "unitType": "FLEET", "location": "Berlin"}]
        )
    [result] = validate_adjustment_orders_partial(
        state, "GERMANY", [{"type": "BUILD", "unitType": "FLEET", "location": "Berlin"}]
    )
    assert "location='Berlin Coast'" in result["error"]
    validate_adjustment_orders(
        state, "GERMANY", [{"type": "BUILD", "unitType": "FLEET", "location": "Berlin Coast"}]
    )


def test_validate_adjustment_orders_rejects_a_fleet_at_a_landlocked_center() -> None:
    base = _state_requiring_one_german_build()
    state = {
        **base,
        "units": [
            unit
            for unit in cast(list[dict[str, object]], base["units"])
            if not (unit["power"] == "GERMANY" and unit["location"] == "Munich")
        ],
    }

    with pytest.raises(IllegalOrderError, match="'Munich' is landlocked"):
        validate_adjustment_orders(
            state, "GERMANY", [{"type": "BUILD", "unitType": "FLEET", "location": "Munich"}]
        )


def test_validate_adjustment_orders_rejects_a_build_when_none_are_permitted() -> None:
    state = _state_requiring_one_german_build()

    with pytest.raises(IllegalOrderError):
        validate_adjustment_orders(
            state, "FRANCE", [{"type": "BUILD", "unitType": "ARMY", "location": "Paris"}]
        )


def test_validate_adjustment_orders_rejects_too_many_builds() -> None:
    state = _state_requiring_one_german_build()

    with pytest.raises(IllegalOrderError, match="Too many"):
        validate_adjustment_orders(
            state,
            "GERMANY",
            [
                {"type": "BUILD", "unitType": "ARMY", "location": "Berlin"},
                {"type": "BUILD", "unitType": "ARMY", "location": "Berlin"},
            ],
        )


def test_lambda_handler_dispatches_engine_actions() -> None:
    state = lambda_handler({"action": "initialize"}, None)

    assert lambda_handler(
        {
            "action": "validate_order",
            "state": state,
            "power": "ENGLAND",
            "order": {"type": "MOVE", "location": "Liverpool", "destination": "Wales"},
        },
        None,
    ) == {"valid": True}

    assert lambda_handler(
        {
            "action": "validate_orders",
            "state": state,
            "power": "ENGLAND",
            "orders": [{"type": "MOVE", "location": "Liverpool", "destination": "Wales"}],
        },
        None,
    ) == {"valid": True}

    assert lambda_handler(
        {
            "action": "validate_build_orders",
            "state": state,
            "power": "ENGLAND",
            "orders": [],
        },
        None,
    ) == {"valid": True}

    with pytest.raises(ValueError, match="Unknown adjudicator action"):
        lambda_handler({"action": "unknown"}, None)


def test_lambda_handler_dispatches_select_active_powers_and_compute_standings() -> None:
    state = {**initialize_standard_game(), "supplyCenters": {"FRANCE": ["Paris"], "GERMANY": []}}
    runtimes = [{"power": "FRANCE", "runtimeArn": "fr"}, {"power": "GERMANY", "runtimeArn": "de"}]

    assert lambda_handler(
        {"action": "select_active_powers", "state": state, "runtimes": runtimes}, None
    ) == {
        "items": [{"power": "FRANCE", "runtimeArn": "fr"}],
        "eliminated": ["GERMANY"],
        "soloWinner": "FRANCE",
    }

    standings = lambda_handler({"action": "compute_standings", "state": state}, None)
    assert standings["winners"] == ["FRANCE"]


# --- Issue #34: per-order partial validators (salvage the legal subset) ---------------------


def test_validate_orders_partial_splits_a_mixed_sheet() -> None:
    state = initialize_standard_game()

    results = validate_orders_partial(
        state,
        "ENGLAND",
        [
            {"type": "HOLD", "location": "London Coast"},
            {"type": "MOVE", "location": "Liverpool", "destination": "Paris"},
        ],
    )

    assert len(results) == 2
    # Input order preserved; the legal order survives, the illegal one is flagged.
    assert results[0]["order"] == {"type": "HOLD", "location": "London Coast"}
    assert results[0]["error"] is None
    assert results[1]["order"]["type"] == "MOVE"
    assert results[1]["error"]
    assert "Paris" in results[1]["error"]


def test_validate_orders_partial_reports_missing_type_clearly() -> None:
    # Issue #71: a malformed order that omits "type" must be rejected with a clear,
    # structured message (not the bare KeyError reason "type"), and the original order
    # must be preserved in the result so the malformed input stays identifiable on replay.
    state = initialize_standard_game()

    results = validate_orders_partial(
        state,
        "ENGLAND",
        [
            {"type": "HOLD", "location": "London Coast"},
            {"location": "Liverpool", "destination": "Paris"},
        ],
    )

    assert len(results) == 2
    assert results[0]["error"] is None
    # The legal order survives; the missing-type order is flagged with a clear reason.
    assert results[1]["error"] is not None
    assert "missing required field: type" in results[1]["error"]
    assert results[1]["error"] != "type"  # the old bare KeyError message
    # The malformed order is preserved verbatim for replay/debugging.
    assert results[1]["order"] == {"location": "Liverpool", "destination": "Paris"}


def test_validate_orders_explains_a_support_missing_its_destination() -> None:
    # Game bb70db6d: qwen3-32b omitted 'destination' on a SUPPORT on every retry, and the
    # generic message ("targeting 'Warsaw'") never told it the field was missing.
    state = initialize_standard_game()
    order = {"type": "SUPPORT", "location": "Moscow", "source": "Warsaw"}

    with pytest.raises(IllegalOrderError) as excinfo:
        validate_orders(
            state,
            "RUSSIA",
            [{"type": "MOVE", "location": "Warsaw", "destination": "Galicia"}, order],
        )
    message = str(excinfo.value)
    assert "missing 'destination'" in message
    assert "set 'destination' to 'Warsaw'" in message

    [result] = validate_orders_partial(state, "RUSSIA", [order])
    assert result["error"] == message


@pytest.mark.parametrize("order_type", ["MOVE", "CONVOY_MOVE"])
def test_validate_orders_explains_a_move_missing_its_destination(order_type: str) -> None:
    state = initialize_standard_game()

    with pytest.raises(IllegalOrderError, match="missing 'destination'"):
        validate_orders(state, "ENGLAND", [{"type": order_type, "location": "Liverpool"}])


def test_validate_orders_partial_drops_duplicate_units_keep_first() -> None:
    state = initialize_standard_game()

    results = validate_orders_partial(
        state, "ENGLAND", [{"type": "HOLD", "location": "Liverpool"}] * 2
    )

    assert results[0]["error"] is None
    assert results[1]["error"] is not None
    assert "Multiple orders submitted" in results[1]["error"]


def test_validate_orders_partial_gives_readable_reasons_for_missing_fields() -> None:
    # A bare KeyError ("'source'") or an empty pydip assertion must never become the reason.
    state = initialize_standard_game()

    results = validate_orders_partial(
        state,
        "FRANCE",
        [
            {"type": "SUPPORT", "location": "Paris", "destination": "Burgundy"},
            {"type": "MOVE", "destination": "Burgundy"},
            {"type": "CONVOY_MOVE", "location": "Marseilles", "destination": "Moscow"},
        ],
    )

    reasons = [result["error"] for result in results]
    assert "missing 'source'" in reasons[0]
    assert reasons[1] == "Order is missing required field: location"
    assert reasons[2] and "CONVOY_MOVE" in reasons[2] and "Marseilles" in reasons[2]


def test_validate_retreat_orders_partial_names_a_missing_destination() -> None:
    state = _state_with_dislodged_french_army()

    (result,) = validate_retreat_orders_partial(
        state, "FRANCE", [{"type": "RETREAT", "location": "Burgundy"}]
    )

    assert result["error"] == "Order is missing required field: destination"


def test_validate_retreat_orders_partial_splits_a_mixed_sheet() -> None:
    state = _state_with_dislodged_french_army()

    # Gascony is a legal retreat for the dislodged French army; the second order for the same
    # unit is a duplicate, so it is rejected with a "Multiple retreat orders" error.
    results = validate_retreat_orders_partial(
        state,
        "FRANCE",
        [
            {"type": "RETREAT", "location": "Burgundy", "destination": "Gascony"},
            {"type": "RETREAT", "location": "Burgundy", "destination": "Paris"},
        ],
    )

    assert len(results) == 2
    assert results[0]["error"] is None
    assert results[1]["error"] is not None
    assert "Multiple retreat orders" in results[1]["error"]


def test_validate_adjustment_orders_partial_enforces_quota_over_valid_subset() -> None:
    state = _state_requiring_one_german_build()

    # GERMANY may build exactly one unit; the second BUILD is over quota.
    results = validate_adjustment_orders_partial(
        state,
        "GERMANY",
        [
            {"type": "BUILD", "unitType": "ARMY", "location": "Berlin"},
            {"type": "BUILD", "unitType": "ARMY", "location": "Berlin"},
        ],
    )

    assert len(results) == 2
    assert results[0]["error"] is None
    assert results[1]["error"] is not None
    assert "Too many adjustment orders" in results[1]["error"]


def _state_requiring_two_german_builds() -> dict[str, object]:
    # Two of GERMANY's three home centers are unoccupied -> permitted builds = 2,
    # so a second (illegal-location) build is judged on location, not on the quota.
    base = initialize_standard_game()
    return {
        **base,
        "phase": "1901-WINTER-ADJUSTMENT",
        "units": [
            unit
            for unit in base["units"]
            if not (unit["power"] == "GERMANY" and unit["location"] in ("Berlin", "Munich"))
        ],
    }


def test_validate_adjustment_orders_partial_keeps_first_drops_illegal_location() -> None:
    state = _state_requiring_two_german_builds()

    # Berlin is a legal build; Vienna is not owned by GERMANY, so it is flagged.
    results = validate_adjustment_orders_partial(
        state,
        "GERMANY",
        [
            {"type": "BUILD", "unitType": "ARMY", "location": "Berlin"},
            {"type": "BUILD", "unitType": "ARMY", "location": "Vienna"},
        ],
    )

    assert results[0]["error"] is None
    assert results[1]["error"] is not None
    assert "Vienna" in results[1]["error"]


def test_validate_adjustment_orders_partial_rejects_duplicate_build_location() -> None:
    state = _state_requiring_two_german_builds()

    # Two builds at the *same* supply center: pydip keeps only one, so the second
    # is flagged as a duplicate rather than reported legal (keep-first).
    results = validate_adjustment_orders_partial(
        state,
        "GERMANY",
        [
            {"type": "BUILD", "unitType": "ARMY", "location": "Berlin"},
            {"type": "BUILD", "unitType": "FLEET", "location": "Berlin Coast"},
        ],
    )

    assert results[0]["error"] is None
    assert results[1]["error"] is not None
    assert "Multiple BUILD orders" in results[1]["error"]


def test_validate_adjustment_orders_partial_rejects_duplicate_disband_unit() -> None:
    state = {
        **initialize_standard_game(),
        "phase": "1901-WINTER-ADJUSTMENT",
        # 4 units for 2 centers -> France must disband 2, so a *second* disband is
        # still within quota and is judged on the duplicate-unit rule (keep-first).
        "units": [
            {"power": "FRANCE", "type": "FLEET", "location": "Mid-Atlantic Ocean"},
            {"power": "FRANCE", "type": "ARMY", "location": "Burgundy"},
            {"power": "FRANCE", "type": "ARMY", "location": "Paris"},
            {"power": "FRANCE", "type": "ARMY", "location": "Marseilles"},
        ],
        "supplyCenters": {
            **initialize_standard_game()["supplyCenters"],
            "FRANCE": ["Marseilles", "Paris"],
        },
    }

    # Disbanding the *same* unit twice is a duplicate; the second is flagged rather
    # than reported legal (keep-first).
    results = validate_adjustment_orders_partial(
        state,
        "FRANCE",
        [
            {"type": "DISBAND", "location": "Paris"},
            {"type": "DISBAND", "location": "Paris"},
        ],
    )

    assert results[0]["error"] is None
    assert results[1]["error"] is not None
    assert "Multiple DISBAND orders" in results[1]["error"]


def test_validate_adjustment_orders_partial_illegal_build_does_not_block_a_later_legal_one() -> (
    None
):
    # An illegal FLEET build on Berlin's land face must not reserve "Berlin" before it is
    # rejected, or a later legal ARMY build there would be wrongly
    # flagged as a duplicate too.
    state = _state_requiring_two_german_builds()

    results = validate_adjustment_orders_partial(
        state,
        "GERMANY",
        [
            {"type": "BUILD", "unitType": "FLEET", "location": "Berlin"},
            {"type": "BUILD", "unitType": "ARMY", "location": "Berlin"},
        ],
    )

    assert results[0]["error"] is not None
    assert results[1]["error"] is None


def _state_requiring_two_russian_builds() -> dict[str, object]:
    base = initialize_standard_game()
    return {
        **base,
        "phase": "1901-WINTER-ADJUSTMENT",
        "units": [
            unit
            for unit in base["units"]
            if not (
                unit["power"] == "RUSSIA"
                and unit["location"] in ("St. Petersburg South Coast", "Moscow")
            )
        ],
    }


def test_validate_adjustment_orders_partial_rejects_duplicate_build_across_divided_coasts() -> None:
    # "St. Petersburg North Coast" and "South Coast" are different strings but share one
    # supply center; pydip's adjustment resolution keeps only one build for it, so the
    # second coast must be flagged as a duplicate rather than reported legal.
    state = _state_requiring_two_russian_builds()

    results = validate_adjustment_orders_partial(
        state,
        "RUSSIA",
        [
            {"type": "BUILD", "unitType": "FLEET", "location": "St. Petersburg North Coast"},
            {"type": "BUILD", "unitType": "FLEET", "location": "St. Petersburg South Coast"},
        ],
    )

    assert results[0]["error"] is None
    assert results[1]["error"] is not None
    assert "Multiple BUILD orders" in results[1]["error"]


def test_lambda_handler_dispatches_partial_validators() -> None:
    state = initialize_standard_game()

    result = lambda_handler(
        {
            "action": "validate_orders_partial",
            "state": state,
            "power": "ENGLAND",
            "orders": [
                {"type": "HOLD", "location": "London Coast"},
                {"type": "MOVE", "location": "Liverpool", "destination": "Paris"},
            ],
        },
        None,
    )

    assert len(result["results"]) == 2
    assert all(
        set(entry) == {"order", "error", "classification", "complexity"}
        for entry in result["results"]
    )
    assert result["results"][0]["error"] is None
    assert result["results"][0]["classification"] == "DEFENSIVE"
    assert result["results"][1]["error"] is not None
    # Illegal (Liverpool can't reach Paris) but still classifiable by shape.
    assert result["results"][1]["classification"] == "OFFENSIVE"
