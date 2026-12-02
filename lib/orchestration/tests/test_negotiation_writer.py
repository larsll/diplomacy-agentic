from typing import Any

import pytest

from orchestration.negotiation_writer import build_pass_frame, evaluate_negotiation_turn

_PHASE = "1901-SPRING-NEGOTIATION-R1"
_TS = "2026-08-27T00:00:00Z"


def _evaluate(tool_calls: list[dict[str, Any]], max_messages: int = 8) -> Any:
    return evaluate_negotiation_turn("FRANCE", _PHASE, 1, _TS, tool_calls, max_messages)


def test_a_turn_yields_ordered_message_frames_then_readiness() -> None:
    result = _evaluate(
        [
            {
                "id": "tool-1",
                "name": "send_messages",
                "input": {
                    "messages": [
                        {"to": "ENGLAND", "body": "Let us cooperate."},
                        {"to": "PUBLIC", "body": "France seeks peace."},
                    ]
                },
            },
            {"id": "tool-2", "name": "submit_orders", "input": {"orders": ["A PAR - BUR"]}},
        ],
        max_messages=3,
    )

    assert result.all_valid and result.ready
    assert [frame["type"] for frame in result.frames] == [
        "MESSAGE",
        "MESSAGE",
        "NEGOTIATION_READY",
    ]
    assert result.frames[0]["payload"] == {
        "from": "FRANCE",
        "to": "ENGLAND",
        "body": "Let us cooperate.",
        "round": 1,
    }
    assert result.frames[2]["payload"] == {"power": "FRANCE", "via": "submit_orders", "round": 1}


def test_the_all_recipient_is_normalized_to_public() -> None:
    result = _evaluate(
        [
            {
                "id": "tool-1",
                "name": "send_messages",
                "input": {"messages": [{"to": "ALL", "body": "Peace for all."}]},
            }
        ],
        max_messages=3,
    )

    assert not result.ready
    assert [frame["payload"] for frame in result.frames] == [
        {"from": "FRANCE", "to": "PUBLIC", "body": "Peace for all.", "round": 1}
    ]


@pytest.mark.parametrize(
    ("call", "via"),
    [
        (
            {"id": "t", "name": "submit_orders", "input": {"orders": ["A PAR - BUR"]}},
            "submit_orders",
        ),
        ({"id": "t", "name": "end_negotiation", "input": {}}, "end_negotiation"),
    ],
)
def test_orders_or_end_negotiation_alone_signals_readiness(call: dict[str, Any], via: str) -> None:
    result = _evaluate([call])

    assert result.ready
    [frame] = result.frames
    assert frame["type"] == "NEGOTIATION_READY"
    assert frame["payload"] == {"power": "FRANCE", "via": via, "round": 1}


def test_diary_entry_calls_are_ignored() -> None:
    result = _evaluate(
        [
            {"id": "tool-1", "name": "diary_entry", "input": {"summary": "s", "plan": "p"}},
            {"id": "tool-2", "name": "submit_orders", "input": {"orders": []}},
        ]
    )

    assert result.all_valid and result.ready
    assert [frame["type"] for frame in result.frames] == ["NEGOTIATION_READY"]


def test_an_invalid_recipient_blocks_the_whole_turn() -> None:
    result = _evaluate(
        [
            {
                "id": "tool-1",
                "name": "send_messages",
                "input": {
                    "messages": [
                        {"to": "ENGLAND", "body": "Let us cooperate."},
                        {"to": "FRANCE", "body": "Hello"},
                    ]
                },
            }
        ],
        max_messages=3,
    )

    assert not result.all_valid
    [tool_result] = result.tool_results
    assert tool_result.status == "error"
    assert "invalid recipient" in tool_result.text


def test_an_unknown_tool_call_is_reported() -> None:
    result = _evaluate([{"id": "tool-1", "name": "file_operations", "input": {}}], max_messages=3)

    assert not result.all_valid
    assert "Unknown tool" in result.tool_results[0].text


def test_empty_send_messages_input_error_points_to_end_negotiation() -> None:
    # Game bb70db6d: qwen3-32b sent send_messages with input {} on every retry.
    result = evaluate_negotiation_turn(
        "RUSSIA",
        "1902-FALL-MOVEMENT",
        2,
        "2026-10-19T13:48:25Z",
        [{"id": "tool-1", "name": "send_messages", "input": {}}],
        8,
    )

    assert not result.all_valid
    [tool_result] = result.tool_results
    assert tool_result.status == "error"
    assert '{"messages": [{"to":' in tool_result.text
    assert "call end_negotiation instead" in tool_result.text


def _send_messages_call(call_id: str, count: int) -> dict[str, Any]:
    return {
        "id": call_id,
        "name": "send_messages",
        "input": {"messages": [{"to": "ENGLAND", "body": f"note {i}"} for i in range(count)]},
    }


@pytest.mark.parametrize("sent", [2, 3])
def test_message_cap_allows_up_to_and_including_the_limit(sent: int) -> None:
    result = evaluate_negotiation_turn(
        "FRANCE", "1901-SPRING-MOVEMENT", 1, "t", [_send_messages_call("t1", sent)], 3
    )

    assert result.all_valid
    assert [frame["type"] for frame in result.frames] == ["MESSAGE"] * sent


def test_message_cap_rejects_the_whole_call_above_the_limit() -> None:
    result = evaluate_negotiation_turn(
        "FRANCE", "1901-SPRING-MOVEMENT", 1, "t", [_send_messages_call("t1", 4)], 3
    )

    assert not result.all_valid
    assert result.frames == []
    [tool_result] = result.tool_results
    assert tool_result.status == "error"
    assert "sent 4 message(s) but only 3 remain" in tool_result.text


def test_message_cap_is_shared_across_send_messages_calls_in_one_turn() -> None:
    result = evaluate_negotiation_turn(
        "FRANCE",
        "1901-SPRING-MOVEMENT",
        1,
        "t",
        [_send_messages_call("t1", 2), _send_messages_call("t2", 2)],
        3,
    )

    assert not result.all_valid
    first, second = result.tool_results
    assert first.status == "success"
    assert second.status == "error"
    assert "only 1 remain" in second.text


def test_empty_placeholder_message_entries_are_dropped() -> None:
    # Game 040994d5: England's model prefixed real messages with {"to": "", "body": ""}.
    result = evaluate_negotiation_turn(
        "ENGLAND",
        "1903-FALL-MOVEMENT",
        1,
        "2026-11-25T07:38:21Z",
        [
            {
                "id": "tool-1",
                "name": "send_messages",
                "input": {
                    "messages": [
                        {"to": "", "body": ""},
                        {"to": ":", "body": ""},
                        {"to": "FRANCE", "body": "Still interested?"},
                    ]
                },
            }
        ],
        8,
    )

    assert result.all_valid
    assert [frame["payload"]["to"] for frame in result.frames] == ["FRANCE"]


def test_placeholder_only_or_bodied_blank_recipient_is_still_rejected() -> None:
    only_placeholder = evaluate_negotiation_turn(
        "ENGLAND",
        "1903-FALL-MOVEMENT",
        1,
        "2026-11-25T07:38:21Z",
        [{"id": "t", "name": "send_messages", "input": {"messages": [{"to": "", "body": ""}]}}],
        8,
    )
    with_body = evaluate_negotiation_turn(
        "ENGLAND",
        "1903-FALL-MOVEMENT",
        1,
        "2026-11-25T07:38:21Z",
        [{"id": "t", "name": "send_messages", "input": {"messages": [{"to": "", "body": "Hi"}]}}],
        8,
    )

    assert not only_placeholder.all_valid
    assert not with_body.all_valid
    assert "invalid recipient" in with_body.tool_results[0].text


def test_build_pass_frame_records_the_ignored_tools() -> None:
    frame = build_pass_frame(
        "FRANCE",
        "1901-SPRING-MOVEMENT",
        2,
        "2026-08-27T00:00:00Z",
        [{"id": "tool-1", "name": "diary_entry", "input": {}}],
    )

    assert frame == {
        "type": "NEGOTIATION_PASS",
        "phase": "1901-SPRING-MOVEMENT",
        "timestamp": "2026-08-27T00:00:00Z",
        "payload": {"power": "FRANCE", "round": 2, "tools": ["diary_entry"]},
    }
