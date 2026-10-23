import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import Mock

import main
import pytest
from attempts import collect_model_attempts, observe_model
from protocol import parse_request
from strands import Agent, ModelRetryStrategy
from strands.models import BedrockModel
from strands.types.exceptions import ContextWindowOverflowException, ModelThrottledException


def _request(stage: str = "ORDERS", **kwargs: Any) -> Any:
    return parse_request(
        {
            "schemaVersion": "1.0",
            "logicalTurnId": "stable-request",
            "role": "FRANCE",
            "stage": stage,
            "actorId": "actor",
            "prompt": "Submit orders.",
            **kwargs,
        }
    )


@pytest.mark.parametrize("recover", [True, False])
@pytest.mark.parametrize("model_id", [None, "qwen.qwen3-32b"])
def test_real_strands_retries_count_failed_streams_without_metadata(
    monkeypatch: pytest.MonkeyPatch, recover: bool, model_id: str | None
) -> None:
    loaded = BedrockModel(model_id="test", region_name="eu-central-1")
    calls = 0

    async def stream(*args: Any, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        nonlocal calls
        calls += 1
        if calls == 1 or not recover:
            raise ModelThrottledException("throttled")
        yield {"messageStart": {"role": "assistant"}}
        yield {"contentBlockStart": {"contentBlockIndex": 0, "start": {}}}
        yield {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": "Ready."}}}
        yield {"contentBlockStop": {"contentBlockIndex": 0}}
        yield {"messageStop": {"stopReason": "end_turn"}}
        yield {"metadata": {"usage": {"inputTokens": 2, "outputTokens": 3}}}

    monkeypatch.setattr(loaded, "stream", stream)
    # Exercise the production factory, not a mock agent or an invented invocation count.
    loader = Mock(return_value=loaded)
    monkeypatch.setattr(main, "load_model", loader)
    monkeypatch.setattr(main, "get_memory_session_manager", lambda *_: None)
    monkeypatch.setattr(main, "_system_prompt", lambda **_: "Play Diplomacy.")
    monkeypatch.setattr(main, "_inline_tools", lambda: [])
    monkeypatch.setattr(
        main,
        "Agent",
        lambda **kwargs: Agent(
            **kwargs,
            callback_handler=None,
            retry_strategy=ModelRetryStrategy(max_attempts=2, initial_delay=0, max_delay=0),
        ),
    )
    factory = main.agent_factory()
    monkeypatch.setattr(main, "get_or_create_agent", factory)

    response = json.loads(asyncio.run(main._run_turn(_request(modelId=model_id), "session")))

    expected_model_id = model_id or "global.anthropic.claude-sonnet-5"
    loader.assert_called_once_with(expected_model_id)
    assert calls == 2
    assert len(response["modelAttempts"]) == calls
    assert len({item["invocationId"] for item in response["modelAttempts"]}) == calls
    assert {item["modelId"] for item in response["modelAttempts"]} == {expected_model_id}
    assert len(response["modelInvocations"]) == int(recover)
    if recover:
        assert response["textOutput"] == "Ready."
        assert "stopReason" not in response
    else:
        assert response["stopReason"] == "model_unavailable"


def test_confirmation_never_enters_the_model_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    loaded = BedrockModel(model_id="test", region_name="eu-central-1")
    calls = 0

    async def stream(*args: Any, **kwargs: Any) -> AsyncIterator[Any]:
        nonlocal calls
        calls += 1
        yield {}

    monkeypatch.setattr(loaded, "stream", stream)
    agent = Agent(model=observe_model(loaded, "test"), callback_handler=None)
    agent.messages.append(
        {
            "role": "assistant",
            "content": [
                {"toolUse": {"toolUseId": "tool", "name": "submit_orders", "input": {}}}
            ],
        }
    )
    monkeypatch.setattr(main, "get_or_create_agent", lambda *_: agent)
    request = _request(
        stage="CONFIRMATION",
        messages=[
            {
                "role": "user",
                "content": [
                    {
                        "toolResult": {
                            "toolUseId": "tool",
                            "status": "success",
                            "content": [{"text": "Accepted."}],
                        }
                    }
                ],
            }
        ],
    )
    first = json.loads(asyncio.run(main._run_turn(request, "session")))
    duplicate = json.loads(asyncio.run(main._run_turn(request, "session")))

    assert first["modelAttempts"] == duplicate["modelAttempts"] == []
    assert calls == 0


def test_unknown_model_exception_still_propagates_without_a_telemetry_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loaded = BedrockModel(model_id="test", region_name="eu-central-1")
    calls = 0

    async def stream(*args: Any, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        nonlocal calls
        calls += 1
        yield {"messageStart": {"role": "assistant"}}
        raise RuntimeError("Unexpected model failure")

    monkeypatch.setattr(loaded, "stream", stream)
    agent = Agent(model=observe_model(loaded, "test"), callback_handler=None)
    monkeypatch.setattr(main, "get_or_create_agent", lambda *_: agent)

    # Unknown errors retain the existing policy: no fabricated success/degradation
    # response. Although the stream was entered, its telemetry cannot reach the bridge.
    with pytest.raises(RuntimeError, match="Unexpected model failure"):
        asyncio.run(main._run_turn(_request(), "session"))

    assert calls == 1


def test_run_turn_excludes_automatic_summary_but_counts_the_actual_overflow_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loaded = BedrockModel(model_id="test", region_name="eu-central-1")
    calls = 0
    summary_calls = 0

    async def stream(*args: Any, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        nonlocal calls, summary_calls
        calls += 1
        if calls == 1:
            raise ContextWindowOverflowException("context overflow")
        is_summary = "invocation_state" not in kwargs
        summary_calls += int(is_summary)
        text = "Earlier conversation summary." if is_summary else "Ready."
        yield {"messageStart": {"role": "assistant"}}
        yield {"contentBlockStart": {"contentBlockIndex": 0, "start": {}}}
        yield {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": text}}}
        yield {"contentBlockStop": {"contentBlockIndex": 0}}
        yield {"messageStop": {"stopReason": "end_turn"}}
        yield {"metadata": {"usage": {"inputTokens": 2, "outputTokens": 3}}}

    monkeypatch.setattr(loaded, "stream", stream)
    agent = Agent(
        model=observe_model(loaded, "test"),
        conversation_manager=main._make_conversation_manager(),
        callback_handler=None,
    )
    agent.messages.extend(
        {
            "role": "user" if index % 2 == 0 else "assistant",
            "content": [{"text": f"Earlier message {index}."}],
        }
        for index in range(22)
    )
    monkeypatch.setattr(main, "get_or_create_agent", lambda *_: agent)

    response = json.loads(asyncio.run(main._run_turn(_request(), "session")))

    assert calls == 3
    assert summary_calls == 1
    assert len(response["modelAttempts"]) == 2  # Initial call plus its genuine retry.
    assert len(response["modelInvocations"]) == 1
    assert response["textOutput"] == "Ready."
    assert "stopReason" not in response


def test_collector_is_scoped_and_metadata_does_not_create_extra_attempts() -> None:
    class Model:
        async def stream(self) -> AsyncIterator[dict[str, Any]]:
            yield {"metadata": {"usage": {"inputTokens": 1}}}
            yield {"metadata": {"usage": {"inputTokens": 1}}}

    model = observe_model(Model(), "test")
    first: list[dict[str, str]] = []
    second: list[dict[str, str]] = []

    async def invoke() -> None:
        async for _ in model.stream():
            pass

    async def run() -> None:
        with collect_model_attempts(first):
            await invoke()
        await invoke()  # Outside a request must not contaminate the previous collector.
        with collect_model_attempts(second):
            await invoke()

    asyncio.run(run())

    assert len(first) == len(second) == 1
    assert first[0]["invocationId"] != second[0]["invocationId"]


def test_concurrent_request_collectors_do_not_mix_model_invocations() -> None:
    class Model:
        async def stream(self) -> AsyncIterator[dict[str, Any]]:
            await asyncio.sleep(0)
            yield {}

    model = observe_model(Model(), "test")
    first: list[dict[str, str]] = []
    second: list[dict[str, str]] = []

    async def invoke(attempts: list[dict[str, str]], count: int) -> None:
        with collect_model_attempts(attempts):
            for _ in range(count):
                async for _ in model.stream():
                    pass

    async def run() -> None:
        await asyncio.gather(invoke(first, 2), invoke(second, 3))

    asyncio.run(run())

    assert len(first) == 2
    assert len(second) == 3
    first_ids = {item["invocationId"] for item in first}
    second_ids = {item["invocationId"] for item in second}
    assert not first_ids & second_ids
