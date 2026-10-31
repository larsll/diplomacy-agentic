import pytest

from agents.harness_bridge.order_shape import order_shape_hint, with_order_shape_hint
from orchestration.negotiation_writer import _validate_send_messages

# Raw submit_orders inputs from Kimi K2.6 on Ollama Cloud, game f40003d1, AUSTRIA 1901 Spring.
KIMI_ATTEMPT_1 = [
    {"location": "Budapest", "order": "MOVE", "to": "Serbia", "unit": "ARMY"},
    {"location": "Vienna", "order": "MOVE", "to": "Galicia", "unit": "ARMY"},
    {"location": "Trieste Coast", "order": "MOVE", "to": "Albania Coast", "unit": "FLEET"},
]
KIMI_ATTEMPT_3 = [
    {"from": "Budapest", "to": "Serbia", "type": "MOVE", "unit": "ARMY"},
    {"from": "Vienna", "to": "Galicia", "type": "MOVE", "unit": "ARMY"},
]


def test_hint_names_unknown_and_missing_fields_and_the_expected_shape() -> None:
    hint = order_shape_hint("ORDERS", KIMI_ATTEMPT_1)

    assert hint is not None
    assert hint.startswith(
        "orders[0], orders[1], orders[2] uses unknown field(s) 'order', 'to', 'unit' and is "
        "missing 'type'."
    )
    for field in ("'type'", "'location'", "'destination'", "'source'"):
        assert field in hint
    assert '{"type": "MOVE", "location": ' in hint


def test_hint_reports_a_missing_location() -> None:
    hint = order_shape_hint("ORDERS", KIMI_ATTEMPT_3)

    assert hint is not None
    assert "uses unknown field(s) 'from', 'to', 'unit' and is missing 'location'." in hint


@pytest.mark.parametrize(
    ("stage", "orders"),
    [
        ("ORDERS", [{"type": "MOVE", "location": "Vienna", "destination": "Galicia"}]),
        ("ORDERS", [{"type": "SUPPORT", "location": "A", "source": "B", "destination": "C"}]),
        ("ORDERS", [{"type": "HOLD", "location": "Vienna"}]),
        ("RETREATS", [{"type": "RETREAT", "location": "A", "destination": "B"}]),
        ("BUILDS", [{"type": "BUILD", "location": "Vienna", "unitType": "ARMY"}]),
        ("BUILDS", []),
    ],
)
def test_no_hint_for_well_formed_orders(stage: str, orders: list[dict[str, str]]) -> None:
    assert order_shape_hint(stage, orders) is None  # type: ignore[arg-type]
    assert with_order_shape_hint("engine error", stage, orders) == "engine error"  # type: ignore[arg-type]


def test_stage_specific_fields() -> None:
    builds = order_shape_hint("BUILDS", [{"type": "BUILD", "location": "Vienna", "unit": "ARMY"}])
    retreats = order_shape_hint(
        "RETREATS", [{"type": "RETREAT", "from": "Vienna", "to": "Bohemia"}]
    )

    assert builds is not None and "'unitType'" in builds and "'unit'" in builds
    assert retreats is not None and "is missing 'location'" in retreats
    assert "'source'" not in retreats


def test_non_list_and_non_object_orders() -> None:
    assert order_shape_hint("ORDERS", {"type": "HOLD"}) is not None
    hint = order_shape_hint("ORDERS", ["A Vienna H"])
    assert hint is not None and hint.startswith("orders[0] must be an object.")


def test_hint_is_appended_to_the_engine_error() -> None:
    text = with_order_shape_hint("Order is missing required field: type", "ORDERS", KIMI_ATTEMPT_1)

    assert text.startswith("Order is missing required field: type orders[0], ")


def test_send_messages_error_spells_out_fields_when_names_are_wrong() -> None:
    error = _validate_send_messages(
        "AUSTRIA", {"messages": [{"to": "ITALY", "content": "Greetings."}]}, 5
    )

    assert error == (
        "messages[0] must have a non-empty 'body'. messages[0] used unknown field(s) "
        "'content'. Each message must be an object using only 'to' (a power name or PUBLIC) "
        "and 'body' (the message text)."
    )


def test_send_messages_recipient_alias_is_reported() -> None:
    error = _validate_send_messages(
        "AUSTRIA", {"messages": [{"recipient": "ITALY", "content": "Greetings."}]}, 5
    )

    assert error is not None
    assert error.startswith("messages[0] has an invalid recipient: None.")
    assert "'content', 'recipient'" in error


def test_send_messages_error_is_unchanged_when_field_names_are_right() -> None:
    error = _validate_send_messages("AUSTRIA", {"messages": [{"to": "ITALY", "body": " "}]}, 5)

    assert error == "messages[0] must have a non-empty 'body'."
