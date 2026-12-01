import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import pytest
from strands import Agent
from strands.models import Model
from strands.types.content import Message
from strands.types.exceptions import ContextWindowOverflowException
from strands.types.tools import ToolResult, ToolUse
from year_window import YearWindowConversationManager, _is_digest, _text_phase


def _user(text: str) -> Message:
    return {"role": "user", "content": [{"text": text}]}


def _tool_call(name: str, call_id: str, tool_input: dict[str, Any]) -> Message:
    block: ToolUse = {"toolUseId": call_id, "name": name, "input": tool_input}
    return {"role": "assistant", "content": [{"toolUse": block}]}


def _tool_result(call_id: str) -> Message:
    result: ToolResult = {"toolUseId": call_id, "status": "success", "content": [{"text": "ok"}]}
    return {"role": "user", "content": [{"toolResult": result}]}


def _state(phase: str) -> str:
    return json.dumps({"phase": phase, "units": []}, sort_keys=True)


def _year(year: int) -> list[Message]:
    """One game year: Spring/Fall negotiation and orders, then the Winter diary of that year."""
    messages: list[Message] = []
    for season, next_phase in (("SPRING", "FALL"), ("FALL", "WINTER")):
        phase = f"{year}-{season}-MOVEMENT"
        call = f"{year}-{season}"
        messages += [
            _user(f"{phase} Negotiation round 1. Received messages:\n(none)\n\n{_state(phase)}"),
            _tool_call("send_messages", f"{call}-msg", {"messages": []}),
            _tool_result(f"{call}-msg"),
            _user(f"{phase} Negotiation round 2. Received messages:\nFRANCE -> ENGLAND: hi"),
            _tool_call("end_negotiation", f"{call}-end", {}),
            _tool_result(f"{call}-end"),
            _user(f"{phase} Orders. Negotiation has ended. Call submit_orders now."),
            _tool_call("submit_orders", f"{call}-orders", {"orders": []}),
            _tool_result(f"{call}-orders"),
        ]
        diary_phase = f"{year}-{next_phase}-MOVEMENT"
        messages += [
            _user(f"Resolved.\n\nResolved game state:\n{_state(diary_phase)}"),
            _tool_call(
                "diary_entry",
                f"{call}-diary",
                {"summary": f"{year} {season} summary", "plan": f"{year} {season} plan"},
            ),
            _tool_result(f"{call}-diary"),
        ]
    return messages


def _history(first: int, last: int) -> list[Message]:
    return [message for year in range(first, last + 1) for message in _year(year)]


def _agent(messages: list[Message], manager: YearWindowConversationManager) -> Agent:
    return Agent(messages=messages, conversation_manager=manager, callback_handler=None)


def _text(message: Message) -> str:
    return str(message["content"][0].get("text", ""))


def _real_messages(agent: Agent) -> list[Message]:
    return [m for m in agent.messages[2:]] if _is_digest(agent.messages[0]) else agent.messages


def test_history_within_the_window_is_untouched() -> None:
    history = _history(1901, 1906)
    agent = _agent(list(history), YearWindowConversationManager(keep_years=5))

    agent.conversation_manager.apply_management(agent)

    assert agent.messages == history
    assert agent.conversation_manager.removed_message_count == 0


def test_the_window_counts_complete_earlier_years_besides_the_current_one() -> None:
    manager = YearWindowConversationManager(keep_years=1)
    agent = _agent([], manager)

    for year in (1901, 1902):
        agent.messages.extend(_year(year))
        manager.apply_management(agent)
    assert agent.messages == _history(1901, 1902)

    agent.messages.extend(_year(1903))
    manager.apply_management(agent)

    assert manager.removed_message_count == len(_year(1901))
    assert "1901 SPRING summary" in _text(agent.messages[0])
    assert "1902 SPRING summary" not in _text(agent.messages[0])
    assert "1902" in _text(agent.messages[2])


def test_years_beyond_the_window_are_dropped_and_diaries_kept() -> None:
    history = _history(1901, 1908)
    manager = YearWindowConversationManager(keep_years=5)
    agent = _agent(list(history), manager)

    manager.apply_management(agent)

    assert _is_digest(agent.messages[0])
    assert agent.messages[1]["role"] == "assistant"
    digest = _text(agent.messages[0])
    for year in (1901, 1902):
        assert f"{year} SPRING summary" in digest
        assert f"{year} FALL plan" in digest
    assert "1903 SPRING summary" not in digest
    kept = agent.messages[2:]
    assert kept == history[manager.removed_message_count :]
    assert kept[0]["role"] == "user" and "toolResult" not in kept[0]["content"][0]
    assert "1903" in _text(kept[0])
    assert [m["role"] for m in agent.messages[:3]] == ["user", "assistant", "user"]


def test_the_window_slides_one_year_at_a_time() -> None:
    manager = YearWindowConversationManager(keep_years=5)
    agent = _agent([], manager)
    played: list[Message] = []

    for year in range(1901, 1909):
        played += _year(year)
        agent.messages.extend(_year(year))
        manager.apply_management(agent)

    digest = _text(agent.messages[0])
    assert manager.removed_message_count == len(_history(1901, 1902))
    assert _real_messages(agent) == played[manager.removed_message_count :]
    for year in (1901, 1902):
        assert digest.count(f"Summary: {year} SPRING summary") == 1
    assert "1903 SPRING summary" not in digest


def test_state_round_trips_through_a_session() -> None:
    history = _history(1901, 1907)
    manager = YearWindowConversationManager()
    agent = _agent(list(history), manager)
    manager.apply_management(agent)

    restored = YearWindowConversationManager()
    prepend = restored.restore_from_session(manager.get_state())

    assert restored.removed_message_count == manager.removed_message_count
    assert prepend == agent.messages[:2]
    assert (prepend or []) + history[restored.removed_message_count :] == agent.messages


def test_overflow_drops_the_oldest_year_even_inside_the_window() -> None:
    manager = YearWindowConversationManager(keep_years=5)
    agent = _agent(_history(1901, 1903), manager)

    manager.reduce_context(agent, ContextWindowOverflowException("too long"))

    assert "1901 SPRING summary" in _text(agent.messages[0])
    assert "1902" in _text(agent.messages[2])


def test_overflow_in_a_single_year_cannot_be_reduced() -> None:
    manager = YearWindowConversationManager()
    agent = _agent(_year(1901), manager)

    with pytest.raises(ContextWindowOverflowException):
        manager.reduce_context(agent, ContextWindowOverflowException("too long"))


def test_history_without_game_years_is_left_alone() -> None:
    manager = YearWindowConversationManager()
    agent = _agent([_user("hello"), {"role": "assistant", "content": [{"text": "hi"}]}], manager)

    manager.apply_management(agent)

    assert len(agent.messages) == 2


def test_a_session_from_the_summarizing_manager_restores_without_error() -> None:
    manager = YearWindowConversationManager()

    prepend = manager.restore_from_session(
        {
            "__name__": "_TurnConversationManager",
            "removed_message_count": 12,
            "summary_message": {"role": "user", "content": [{"toolUse": {"name": "x"}}]},
        }
    )

    assert prepend is None
    assert manager.removed_message_count == 12


class _OverflowOnceModel(Model):
    def __init__(self) -> None:
        self.calls: list[list[Message]] = []

    def update_config(self, **model_config: Any) -> None:
        pass

    def get_config(self) -> dict[str, Any]:
        return {}

    async def structured_output(self, *args: Any, **kwargs: Any) -> AsyncIterator[Any]:  # type: ignore[override]
        yield {}

    async def stream(self, messages: Any, *args: Any, **kwargs: Any) -> AsyncIterator[Any]:
        self.calls.append(list(messages))
        if len(self.calls) == 1:
            raise ContextWindowOverflowException("prompt is too long")
        yield {"messageStart": {"role": "assistant"}}
        yield {"contentBlockStart": {"start": {}}}
        yield {"contentBlockDelta": {"delta": {"text": "done"}}}
        yield {"contentBlockStop": {}}
        yield {"messageStop": {"stopReason": "end_turn"}}


def test_an_overflowing_turn_is_retried_with_a_valid_reduced_history() -> None:
    model = _OverflowOnceModel()
    agent = Agent(
        model=model,
        messages=_history(1901, 1903),
        conversation_manager=YearWindowConversationManager(),
        callback_handler=None,
    )

    asyncio.run(agent.invoke_async("1904-SPRING-MOVEMENT Negotiation round 1."))

    retried = model.calls[1]
    assert len(retried) < len(model.calls[0])
    assert all(
        "toolUse" not in block for m in retried if m["role"] == "user" for block in m["content"]
    )
    assert [m["role"] for m in retried[:3]] == ["user", "assistant", "user"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1903-FALL-MOVEMENT Orders. Negotiation has ended.", "1903-FALL-MOVEMENT"),
        ("1903-SPRING-MOVEMENT Diary. Before Fall negotiation begins", "1903-SPRING-MOVEMENT"),
        (f"Negotiation has ended.\n\n{_state('1902-FALL-MOVEMENT')}", "1902-FALL-MOVEMENT"),
        ("Negotiation has ended. Call submit_orders now.", None),
    ],
)
def test_text_phase_reads_the_header_or_legacy_trailing_state(
    text: str, expected: str | None
) -> None:
    assert _text_phase(text) == expected


def test_each_power_trims_to_its_own_window() -> None:
    history = _history(1901, 1907)
    short, long = YearWindowConversationManager(keep_years=2), YearWindowConversationManager(7)
    short_agent = _agent(list(history), short)
    long_agent = _agent(list(history), long)

    short.apply_management(short_agent)
    long.apply_management(long_agent)

    assert "1905" in _text(_real_messages(short_agent)[0])
    assert "1904 FALL plan" in _text(short_agent.messages[0])
    assert long_agent.messages == history


def test_a_smaller_window_on_a_restored_session_trims_without_corruption() -> None:
    history = _history(1901, 1907)
    first = YearWindowConversationManager(keep_years=5)
    agent = _agent(list(history), first)
    first.apply_management(agent)

    smaller = YearWindowConversationManager(keep_years=3)
    smaller.restore_from_session(first.get_state())
    smaller.apply_management(agent)

    assert _is_digest(agent.messages[0])
    assert agent.messages[1]["role"] == "assistant"
    assert agent.messages[2]["role"] == "user" and "1904" in _text(agent.messages[2])
    assert "1901 SPRING summary" in _text(agent.messages[0])
    assert "1903 SPRING summary" in _text(agent.messages[0])
    assert "1904 SPRING summary" not in _text(agent.messages[0])


@pytest.mark.parametrize("keep_years", [0, -1])
def test_a_window_below_one_year_is_rejected(keep_years: int) -> None:
    with pytest.raises(ValueError, match="at least 1"):
        YearWindowConversationManager(keep_years=keep_years)


def test_the_digest_labels_each_entry_with_the_phase_it_was_written_before() -> None:
    manager = YearWindowConversationManager(keep_years=1)
    agent = _agent(_history(1901, 1903), manager)

    manager.apply_management(agent)

    digest = _text(agent.messages[0])
    assert "[written before 1901-FALL-MOVEMENT]\nSummary: 1901 SPRING summary" in digest
    assert "[written before 1901-WINTER-MOVEMENT]\nSummary: 1901 FALL summary" in digest


def test_a_diary_written_before_any_phase_prompt_gets_a_generic_label() -> None:
    history = [
        _tool_call("diary_entry", "early", {"summary": "early note", "plan": ""}),
        _tool_result("early"),
        *_history(1901, 1903),
    ]
    manager = YearWindowConversationManager(keep_years=1)
    agent = _agent(history, manager)

    manager.apply_management(agent)

    assert "[written before an earlier phase]\nSummary: early note" in _text(agent.messages[0])


def test_the_kept_history_never_opens_with_a_tool_result() -> None:
    mixed_start: Message = {
        "role": "user",
        "content": [
            {"toolResult": {"toolUseId": "t", "status": "success", "content": [{"text": "ok"}]}},
            {"text": "1902-SPRING-MOVEMENT Negotiation round 1."},
        ],
    }
    history = [*_year(1901), mixed_start, *_year(1902)[1:], *_year(1903)]
    manager = YearWindowConversationManager(keep_years=1)
    agent = _agent(history, manager)

    manager.apply_management(agent)

    kept = agent.messages[2:]
    assert kept[0]["role"] == "user" and "toolResult" not in kept[0]["content"][0]
    assert "1902-SPRING-MOVEMENT Negotiation round 2" in _text(kept[0])


def test_overflow_keeps_at_most_the_window_when_many_years_are_held() -> None:
    manager = YearWindowConversationManager(keep_years=1)
    agent = _agent(_history(1901, 1905), manager)

    manager.reduce_context(agent, ContextWindowOverflowException("too long"))

    kept = _real_messages(agent)
    assert "1904-SPRING-MOVEMENT" in _text(kept[0])
    assert not any("1903-" in _text(m) for m in kept if m["content"][0].get("text"))
