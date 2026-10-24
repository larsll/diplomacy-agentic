import asyncio
import json
import time
from collections.abc import AsyncIterator, Iterator
from typing import Any

import main
import pytest
from botocore.exceptions import EventStreamError
from call_counter import ModelCallCounter, count_model_calls, exclude_model_calls, observe_model
from protocol import SCHEMA_VERSION, parse_request
from strands import Agent
from strands.agent.conversation_manager import SummarizingConversationManager
from strands.models import BedrockModel
from strands.types.exceptions import ModelThrottledException


class _FakeModel:
    async def stream(self, *_: object, **__: object) -> AsyncIterator[str]:
        yield "event"


def _drain(model: Any) -> None:
    async def run() -> None:
        async for _ in model.stream():
            pass

    asyncio.run(run())


def _request(**extra: object) -> Any:
    return parse_request(
        {
            "schemaVersion": SCHEMA_VERSION,
            "logicalTurnId": "turn",
            "role": "GERMANY",
            "stage": "ORDERS",
            "actorId": "actor",
            "messages": [{"role": "user", "content": [{"text": "Negotiate."}]}],
            **extra,
        }
    )


def _answer() -> Iterator[dict[str, object]]:
    yield {"messageStart": {"role": "assistant"}}
    yield {"contentBlockStart": {"contentBlockIndex": 0, "start": {}}}
    yield {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": "Ready."}}}
    yield {"contentBlockStop": {"contentBlockIndex": 0}}
    yield {"messageStop": {"stopReason": "end_turn"}}
    yield {"metadata": {"usage": {"inputTokens": 3, "outputTokens": 2}}}


def test_counter_counts_stream_entries_only_inside_a_counting_scope() -> None:
    model = observe_model(_FakeModel())
    counter = ModelCallCounter()

    _drain(model)
    with count_model_calls(counter):
        _drain(model)
        _drain(model)
        with exclude_model_calls():
            _drain(model)
        _drain(model)

    assert counter.started == 3
    assert counter.failed(completed=1) == 2
    assert counter.failed(completed=5) == 0


def test_automatic_summaries_are_not_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    model = observe_model(_FakeModel())

    def reduce_with_a_model_call(*_: object, **__: object) -> None:
        _drain(model)

    monkeypatch.setattr(SummarizingConversationManager, "reduce_context", reduce_with_a_model_call)
    counter = ModelCallCounter()

    with count_model_calls(counter):
        main._make_conversation_manager().reduce_context(Agent(callback_handler=None), None)

    assert counter.started == 0


def test_a_clean_turn_reports_no_failed_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    loaded = BedrockModel(model_id="test", region_name="eu-central-1")

    async def stream(*_: object, **__: object) -> AsyncIterator[dict[str, object]]:
        for event in _answer():
            yield event

    monkeypatch.setattr(loaded, "stream", stream)
    observe_model(loaded)
    agent = Agent(model=loaded, checkpointing=True, callback_handler=None)
    monkeypatch.setattr(main, "get_or_create_agent", lambda *_: agent)

    response = json.loads(asyncio.run(main._run_turn(_request(), "session")))

    assert response["failedModelCalls"] == 0
    assert len(response["modelInvocations"]) == 1


def test_a_failed_stream_is_counted_without_usage(monkeypatch: pytest.MonkeyPatch) -> None:
    loaded = BedrockModel(model_id="test", region_name="eu-central-1")
    calls = 0

    async def stream(*_: object, **__: object) -> AsyncIterator[dict[str, object]]:
        nonlocal calls
        calls += 1
        yield {"messageStart": {"role": "assistant"}}
        if calls == 1:
            raise EventStreamError(
                {"Error": {"Code": "serviceUnavailableException", "Message": "unavailable"}},
                "ConverseStream",
            )
        for event in _answer():
            yield event

    monkeypatch.setattr(loaded, "stream", stream)
    observe_model(loaded)
    agent = Agent(model=loaded, checkpointing=True, callback_handler=None)
    monkeypatch.setattr(main, "get_or_create_agent", lambda *_: agent)

    first = json.loads(asyncio.run(main._run_turn(_request(), "session")))
    second = json.loads(asyncio.run(main._run_turn(_request(), "session")))

    assert first["stopReason"] == "model_unavailable"
    assert first["modelInvocations"] == []
    assert first["failedModelCalls"] == 1
    assert second["failedModelCalls"] == 0
    assert len(second["modelInvocations"]) == 1


def test_strands_internal_throttling_retry_is_counted_as_a_failed_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loaded = BedrockModel(model_id="test", region_name="eu-central-1")
    calls = 0

    async def stream(*_: object, **__: object) -> AsyncIterator[dict[str, object]]:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ModelThrottledException("throttled")
        for event in _answer():
            yield event

    monkeypatch.setattr(loaded, "stream", stream)
    observe_model(loaded)
    agent = Agent(model=loaded, checkpointing=True, callback_handler=None)
    monkeypatch.setattr(main, "get_or_create_agent", lambda *_: agent)

    response = json.loads(asyncio.run(main._run_turn(_request(), "session")))

    assert calls == 2
    assert "stopReason" not in response
    assert len(response["modelInvocations"]) == 1
    assert response["failedModelCalls"] == 1


def test_a_call_cancelled_at_the_deadline_is_counted_as_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loaded = BedrockModel(model_id="test", region_name="eu-central-1")

    def stalled_stream() -> Iterator[dict[str, object]]:
        yield {"messageStart": {"role": "assistant"}}
        time.sleep(3)

    monkeypatch.setattr(loaded.client, "converse_stream", lambda **_: {"stream": stalled_stream()})
    monkeypatch.setattr(main, "_DEADLINE_MARGIN_SECONDS", 0)
    observe_model(loaded)
    agent = Agent(model=loaded, checkpointing=True, callback_handler=None, retry_strategy=None)
    monkeypatch.setattr(main, "get_or_create_agent", lambda *_: agent)

    response = json.loads(asyncio.run(main._run_turn(_request(timeoutSeconds=1), "session")))

    assert response["stopReason"] == "model_unavailable"
    assert response["modelInvocations"] == []
    assert response["failedModelCalls"] == 1
