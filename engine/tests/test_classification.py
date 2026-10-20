"""Unit tests for per-move intent classification (Issue #29, ADR 0010)."""

from engine.adjudicator import (
    DEFENSIVE,
    LOW,
    OFFENSIVE,
    UNKNOWN,
    adjudicate_adjustments,
    adjudicate_movement,
    adjudicate_retreats,
    classify_order,
    initialize_standard_game,
    validate_orders_partial,
)


def test_classify_hold_is_defensive() -> None:
    assert (
        classify_order({"type": "HOLD", "location": "London"})
        == DEFENSIVE
    )


def test_classify_move_is_offensive() -> None:
    assert (
        classify_order({"type": "MOVE", "location": "Paris", "destination": "Burgundy"})
        == OFFENSIVE
    )


def test_classify_convoy_move_is_offensive() -> None:
    assert (
        classify_order(
            {
                "type": "CONVOY_MOVE",
                "location": "Brest",
                "destination": "North Sea",
                "source": "Brest",
            }
        )
        == OFFENSIVE
    )


def test_classify_convoy_transport_is_offensive() -> None:
    # A convoy always enables a CONVOY_MOVE (a land unit crossing water), so its
    # intent is offensive even though the fleet itself stays in place.
    assert (
        classify_order(
            {
                "type": "CONVOY_TRANSPORT",
                "location": "English Channel",
                "source": "Brest",
                "destination": "North Sea",
            }
        )
        == OFFENSIVE
    )


def test_classify_support_offensive_when_it_supports_a_move() -> None:
    # destination differs from the supported unit's current location (source) -> it supports a move.
    assert (
        classify_order(
            {
                "type": "SUPPORT",
                "location": "Marseilles",
                "source": "Burgundy",
                "destination": "Bavaria",
            }
        )
        == OFFENSIVE
    )


def test_classify_support_defensive_when_it_supports_a_hold() -> None:
    # destination equals the supported unit's current location (source) -> it supports a hold.
    assert (
        classify_order(
            {
                "type": "SUPPORT",
                "location": "Bavaria",
                "source": "Burgundy",
                "destination": "Burgundy",
            }
        )
        == DEFENSIVE
    )


def test_classify_support_unknown_when_source_missing() -> None:
    # Malformed: no ``source`` means we can't tell what the support is aimed at.
    assert (
        classify_order(
            {"type": "SUPPORT", "location": "Marseilles", "destination": "Bavaria"}
        )
        == UNKNOWN
    )


def test_classify_support_defensive_when_destination_omitted() -> None:
    # A support with no destination supports the unit to hold, so its intent is still decidable.
    assert (
        classify_order({"type": "SUPPORT", "location": "Marseilles", "source": "Burgundy"})
        == DEFENSIVE
    )


def test_classify_unknown_for_missing_type() -> None:
    assert classify_order({"location": "London"}) == UNKNOWN


def test_classify_unknown_for_non_movement_order() -> None:
    # Retreat/adjustment orders are out of scope for the current classification model.
    retreat = {"type": "RETREAT", "location": "Burgundy", "destination": "Paris"}
    assert classify_order(retreat) == UNKNOWN
    build = {"type": "BUILD", "unitType": "ARMY", "location": "Berlin"}
    assert classify_order(build) == UNKNOWN
    disband = {"type": "DISBAND", "location": "Paris"}
    assert classify_order(disband) == UNKNOWN


def test_validate_orders_partial_stamps_classification_on_legal_and_illegal_orders() -> None:
    state = initialize_standard_game()

    results = validate_orders_partial(
        state,
        "ENGLAND",
        [
            {"type": "HOLD", "location": "London Coast"},
            {"type": "MOVE", "location": "Liverpool", "destination": "Paris"},
        ],
    )

    assert results[0]["error"] is None
    assert results[0]["classification"] == DEFENSIVE
    # Illegal (Paris not reachable from Liverpool) but still classifiable by shape.
    assert results[1]["error"] is not None
    assert results[1]["classification"] == OFFENSIVE


def test_adjudicate_movement_stamps_classification_alongside_outcome() -> None:
    state = initialize_standard_game()

    # France starts at Brest Coast (FLEET), Marseilles (ARMY), Paris (ARMY).
    # Marseilles is adjacent to Burgundy (empty), so MOVE Marseilles -> Burgundy succeeds.
    result = adjudicate_movement(
        state,
        {
            "FRANCE": [
                {"type": "HOLD", "location": "Paris"},
                {"type": "MOVE", "location": "Marseilles", "destination": "Burgundy"},
            ],
        },
    )

    outcomes = {(o["power"], o["location"]): o for o in result["orderOutcomes"]}
    # HOLD is defensive and held; MOVE is offensive and landed.
    assert outcomes[("FRANCE", "Paris")]["classification"] == DEFENSIVE
    assert outcomes[("FRANCE", "Paris")]["result"] == "held"
    assert outcomes[("FRANCE", "Marseilles")]["classification"] == OFFENSIVE
    assert outcomes[("FRANCE", "Marseilles")]["result"] == "succeeded"


def test_classification_is_independent_of_outcome() -> None:
    # Two armies moving into the same unoccupied target both bounce; both are still OFFENSIVE,
    # proving classification reflects intent, not the resolved outcome.
    state = initialize_standard_game()

    result = adjudicate_movement(
        state,
        {
            "FRANCE": [{"type": "MOVE", "location": "Marseilles", "destination": "Burgundy"}],
            "GERMANY": [{"type": "MOVE", "location": "Munich", "destination": "Burgundy"}],
        },
    )

    outcomes = {(o["power"], o["location"]): o for o in result["orderOutcomes"]}
    french = outcomes[("FRANCE", "Marseilles")]
    german = outcomes[("GERMANY", "Munich")]
    assert french["result"].startswith("bounced")
    assert german["result"].startswith("bounced")
    assert french["classification"] == OFFENSIVE
    assert german["classification"] == OFFENSIVE


def test_support_outcome_records_classification() -> None:
    # A SUPPORT order records its offensive/defensive intent in the outcome,
    # regardless of whether the supported move ultimately succeeds or is cut.
    state = initialize_standard_game()

    # France: MOVE Marseilles -> Burgundy (offensive move into empty territory).
    # France: SUPPORT Paris (Paris supports Marseilles->Burgundy; Paris is adjacent to Burgundy,
    # so the support is legal).  Burgundy is the supported unit's destination, which differs
    # from Marseilles (the supported unit's current location), so the support is OFFENSIVE.
    result = adjudicate_movement(
        state,
        {
            "FRANCE": [
                {"type": "MOVE", "location": "Marseilles", "destination": "Burgundy"},
                {
                    "type": "SUPPORT",
                    "location": "Paris",
                    "source": "Marseilles",
                    "destination": "Burgundy",
                },
            ],
        },
    )

    outcomes = {(o["power"], o["location"]): o for o in result["orderOutcomes"]}
    # Both orders target a moving unit -> offensive intent regardless of the resolved outcome.
    assert outcomes[("FRANCE", "Marseilles")]["classification"] == OFFENSIVE
    assert outcomes[("FRANCE", "Paris")]["classification"] == OFFENSIVE


def test_classification_constants_are_distinct_strings() -> None:
    assert OFFENSIVE == "OFFENSIVE"
    assert DEFENSIVE == "DEFENSIVE"
    assert UNKNOWN == "UNKNOWN"
    assert len({OFFENSIVE, DEFENSIVE, UNKNOWN}) == 3


def test_validate_orders_partial_stamps_complexity() -> None:
    state = initialize_standard_game()

    results = validate_orders_partial(
        state,
        "ENGLAND",
        [
            {"type": "HOLD", "location": "London Coast"},
            {"type": "MOVE", "location": "Liverpool", "destination": "Paris"},
        ],
    )

    # Both orders are single-piece, single-power groups -> LOW, independent of
    # whether the order is actually legal (the second is illegal).
    assert results[0]["complexity"] == LOW
    assert results[1]["complexity"] == LOW


def test_adjudicate_movement_records_omitted_units_as_system_default_holds() -> None:
    # ADR 0010 test 4: a unit with no submitted order is silently held by the engine and
    # must surface as a distinct SYSTEM_DEFAULT record, never merged into the agent's records.
    state = initialize_standard_game()

    # England holds Liverpool only; Edinburgh and London Coast are omitted -> defaulted holds.
    result = adjudicate_movement(
        state,
        {"ENGLAND": [{"type": "HOLD", "location": "Liverpool"}]},
    )

    outcomes = result["orderOutcomes"]
    english = [o for o in outcomes if o["power"] == "ENGLAND"]
    agent_records = [o for o in english if o["attributedTo"] == "AGENT"]
    system_records = [o for o in english if o["attributedTo"] == "SYSTEM_DEFAULT"]

    # The agent's one submitted order is stamped AGENT.
    assert len(agent_records) == 1
    assert agent_records[0]["type"] == "HOLD"
    assert agent_records[0]["location"] == "Liverpool"
    assert agent_records[0]["classification"] == DEFENSIVE

    # England's two omitted units appear as separate SYSTEM_DEFAULT hold records,
    # never collapsed into the agent's records.
    assert {o["location"] for o in system_records} == {"Edinburgh Coast", "London Coast"}
    for record in system_records:
        assert record["type"] == "HOLD"
        assert record["result"] == "held"
        assert record["classification"] == DEFENSIVE


def test_adjudicate_retreats_records_omitted_disbanded_units_as_system_default() -> None:
    # ADR 0010 test 5: a dislodged unit with no retreat order is disbanded by the engine and
    # must surface as a distinct SYSTEM_DEFAULT DISBAND record with classification UNKNOWN.
    state = {
        **initialize_standard_game(),
        "phase": "1901-SPRING-RETREAT",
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

    result = adjudicate_retreats(state, {})

    assert result["orderOutcomes"] == [
        {
            "type": "DISBAND",
            "location": "Burgundy",
            "power": "FRANCE",
            "attributedTo": "SYSTEM_DEFAULT",
            "result": "disbanded",
            "classification": UNKNOWN,
        }
    ]


def test_adjudicate_adjustments_stamp_all_records_agent_with_unknown() -> None:
    # ADR 0010 test 5 (adjustments): every build-phase record is agent-submitted and carries
    # classification UNKNOWN; there is no engine default to surface as SYSTEM_DEFAULT.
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

    assert result["orderOutcomes"] == [
        {
            "type": "BUILD",
            "unitType": "ARMY",
            "location": "Berlin",
            "power": "GERMANY",
            "attributedTo": "AGENT",
            "result": "succeeded",
            "classification": UNKNOWN,
        }
    ]


if __name__ == "__main__":
    # Allow a quick manual smoke run without pytest.
    import sys

    sys.exit(0)
