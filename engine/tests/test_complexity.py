"""Unit tests for per-move complexity grading (Issue #29, ADR 0010).

Complexity is relational: it depends on the coordination group an order belongs
to, so it is always graded over a list of orders (possibly from several powers),
not a single order in isolation. The tests here exercise the pure function
``complexity_for_orders`` directly — using synthetic orders and a synthetic
``state`` — so they pin the grading rules (pieces per power, cross-power
collaboration) without depending on specific Diplomacy map adjacency.
"""

from engine.adjudicator import (
    HIGH,
    LOW,
    MEDIUM,
    complexity_for_orders,
)


def _state(placement: list[tuple[str, str]]) -> dict[str, object]:
    """Build a minimal ``state`` whose ``units`` list carries territory -> power."""
    return {
        "units": [
            {"power": power, "type": "ARMY", "location": location} for power, location in placement
        ]
    }


# --- Shape-based grading (single power, ``powers`` supplied) -----------------


def test_empty_orders_returns_empty() -> None:
    assert complexity_for_orders([], None, None) == []


def test_lone_move_is_low() -> None:
    orders = [{"type": "MOVE", "location": "A", "destination": "B"}]
    assert complexity_for_orders(orders, ["ENGLAND"]) == [LOW]


def test_lone_hold_is_low() -> None:
    orders = [{"type": "HOLD", "location": "A"}]
    assert complexity_for_orders(orders, ["ENGLAND"]) == [LOW]


def test_move_with_one_support_is_medium_for_both() -> None:
    orders = [
        {"type": "MOVE", "location": "A", "destination": "B"},
        {"type": "SUPPORT", "location": "C", "source": "A", "destination": "B"},
    ]
    assert complexity_for_orders(orders, ["ENGLAND", "ENGLAND"]) == [MEDIUM, MEDIUM]


def test_move_with_two_supports_is_high_for_all() -> None:
    orders = [
        {"type": "MOVE", "location": "A", "destination": "B"},
        {"type": "SUPPORT", "location": "C", "source": "A", "destination": "B"},
        {"type": "SUPPORT", "location": "D", "source": "A", "destination": "B"},
    ]
    assert complexity_for_orders(orders, ["ENGLAND"] * 3) == [HIGH, HIGH, HIGH]


def test_convoy_move_with_one_transport_is_medium() -> None:
    orders = [
        {"type": "CONVOY_MOVE", "location": "A", "destination": "B", "source": "A"},
        {"type": "CONVOY_TRANSPORT", "location": "W", "source": "A", "destination": "B"},
    ]
    assert complexity_for_orders(orders, ["ENGLAND", "ENGLAND"]) == [MEDIUM, MEDIUM]


def test_convoy_move_with_two_transports_is_high() -> None:
    orders = [
        {"type": "CONVOY_MOVE", "location": "A", "destination": "B", "source": "A"},
        {"type": "CONVOY_TRANSPORT", "location": "W1", "source": "A", "destination": "B"},
        {"type": "CONVOY_TRANSPORT", "location": "W2", "source": "A", "destination": "B"},
    ]
    assert complexity_for_orders(orders, ["ENGLAND"] * 3) == [HIGH, HIGH, HIGH]


def test_support_of_default_hold_is_medium() -> None:
    # Only the support was submitted; the supported unit default-holds. The group
    # still spans two distinct territories (the actor and the supported unit), so
    # it is MEDIUM, not LOW.
    orders = [{"type": "SUPPORT", "location": "C", "source": "A"}]
    assert complexity_for_orders(orders, ["ENGLAND"]) == [MEDIUM]


# --- Cross-power collaboration forces HIGH regardless of piece count ---------


def test_cross_power_support_is_high() -> None:
    # A foreign unit supporting this power's move: two pieces, two powers -> HIGH.
    orders = [
        {"type": "MOVE", "location": "A", "destination": "B"},
        {"type": "SUPPORT", "location": "C", "source": "A", "destination": "B"},
    ]
    assert complexity_for_orders(orders, ["ENGLAND", "FRANCE"]) == [HIGH, HIGH]


def test_cross_power_detected_from_state_when_powers_omitted() -> None:
    # Same collaboration, but the powers come from ``state["units"]`` (the
    # single-submitter call path) rather than the ``powers`` list.
    orders = [{"type": "SUPPORT", "location": "C", "source": "A"}]
    state = _state([("ENGLAND", "C"), ("FRANCE", "A")])
    assert complexity_for_orders(orders, None, state) == [HIGH]


def test_same_power_detected_from_state_is_medium() -> None:
    # The support and the supported unit belong to the same power per state ->
    # two pieces, one power -> MEDIUM (the state path mirrors the ``powers`` path).
    orders = [{"type": "SUPPORT", "location": "C", "source": "A"}]
    state = _state([("ENGLAND", "C"), ("ENGLAND", "A")])
    assert complexity_for_orders(orders, None, state) == [MEDIUM]


def test_disconnected_orders_are_graded_independently() -> None:
    # Two unrelated single-piece orders in the same submission list: each is its
    # own component and stays LOW — complexity never inflates across components.
    orders = [
        {"type": "MOVE", "location": "A", "destination": "B"},
        {"type": "MOVE", "location": "C", "destination": "D"},
    ]
    assert complexity_for_orders(orders, ["ENGLAND", "ENGLAND"]) == [LOW, LOW]


def test_bare_and_coast_names_of_a_single_coast_fleet_grade_the_same() -> None:
    # The engine accepts "Brest" for the fleet at "Brest Coast" (#115); so must the grading.
    for source in ("Brest", "Brest Coast"):
        orders = [
            {"type": "MOVE", "location": "Brest Coast", "destination": "English Channel"},
            {"type": "SUPPORT", "location": "Paris", "source": source, "destination": "Picardy"},
        ]
        assert complexity_for_orders(orders, ["FRANCE", "FRANCE"]) == [MEDIUM, MEDIUM], source


def test_cross_power_support_naming_a_fleet_by_its_bare_territory_is_high() -> None:
    state = {
        "units": [
            {"power": "FRANCE", "type": "FLEET", "location": "Brest Coast"},
            {"power": "ENGLAND", "type": "FLEET", "location": "London Coast"},
        ]
    }
    orders = [
        {"type": "HOLD", "location": "Brest Coast"},
        {"type": "SUPPORT", "location": "London Coast", "source": "Brest", "destination": "Brest"},
    ]

    assert complexity_for_orders(orders, None, state) == [HIGH, HIGH]
