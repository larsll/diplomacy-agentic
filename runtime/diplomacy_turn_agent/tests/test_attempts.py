import asyncio
import json
import threading
import time
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import Mock

import main
import pytest
from attempts import collect_model_attempts, failure_category, observe_model
from botocore.exceptions import ClientError, EndpointConnectionError, ReadTimeoutError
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
@pytest.mark.parametrize("retry_reason", [None, "CONTENT"])
def test_real_strands_retries_count_failed_streams_without_metadata(
    monkeypatch: pytest.MonkeyPatch,
    recover: bool,
    model_id: str | None,
    retry_reason: str | None,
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

    response = json.loads(
        asyncio.run(main._run_turn(_request(modelId=model_id, retryReason=retry_reason), "session"))
    )

    expected_model_id = model_id or "global.anthropic.claude-sonnet-5"
    loader.assert_called_once_with(expected_model_id)
    assert calls == 2
    assert len(response["modelAttempts"]) == calls
    assert len({item["invocationId"] for item in response["modelAttempts"]}) == calls
    assert {item["modelId"] for item in response["modelAttempts"]} == {expected_model_id}
    assert len(response["modelInvocations"]) == int(recover)
    assert [attempt.get("retryReason") for attempt in response["modelAttempts"]] == [
        retry_reason,
        "TECHNICAL",
    ]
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
            "content": [{"toolUse": {"toolUseId": "tool", "name": "submit_orders", "input": {}}}],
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


@pytest.mark.parametrize("technical_first", [False, True])
@pytest.mark.parametrize("summary_fails", [False, True])
def test_run_turn_excludes_automatic_summary_but_counts_the_actual_overflow_retry(
    monkeypatch: pytest.MonkeyPatch,
    technical_first: bool,
    summary_fails: bool,
) -> None:
    loaded = BedrockModel(model_id="test", region_name="eu-central-1")
    calls = 0
    summary_calls = 0

    async def stream(*args: Any, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        nonlocal calls, summary_calls
        calls += 1
        if technical_first and calls == 1:
            raise ModelThrottledException("busy")
        if calls == 1 + int(technical_first):
            raise ContextWindowOverflowException("context overflow")
        is_summary = "invocation_state" not in kwargs
        summary_calls += int(is_summary)
        if is_summary and summary_fails:
            raise ModelThrottledException("summary unavailable")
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
        retry_strategy=ModelRetryStrategy(max_attempts=2, initial_delay=0, max_delay=0),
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

    if summary_fails:
        assert calls == 2 + int(technical_first)
        assert summary_calls == 1
        assert [attempt.get("retryReason") for attempt in response["modelAttempts"]] == [
            None,
            *(["TECHNICAL"] if technical_first else []),
        ]
        assert response["stopReason"] == "model_unavailable"
        assert response["modelInvocations"] == []
        assert agent.state.get(main._RETRY_STATE_KEY) == {
            "logicalTurnId": "stable-request",
            "retryReason": "TECHNICAL",
        }
        resumed = json.loads(asyncio.run(main._run_turn(_request(), "session")))
        assert [item.get("retryReason") for item in resumed["modelAttempts"]] == ["TECHNICAL"]
        return
    assert calls == 3 + int(technical_first)
    assert summary_calls == 1
    assert len(response["modelAttempts"]) == 2 + int(technical_first)
    assert [attempt.get("retryReason") for attempt in response["modelAttempts"]] == [
        None,
        *(["TECHNICAL"] if technical_first else []),
        "CONTENT",
    ]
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


@pytest.mark.parametrize(
    ("error", "category"),
    [
        (ContextWindowOverflowException("overflow"), "CONTENT"),
        (ModelThrottledException("busy"), "TECHNICAL"),
        (TimeoutError(), "TECHNICAL"),
        (ReadTimeoutError(endpoint_url="https://example.test"), "TECHNICAL"),
        (EndpointConnectionError(endpoint_url="https://example.test"), "TECHNICAL"),
        (ClientError({"Error": {"Code": "serviceUnavailableException"}}, "Stream"), "TECHNICAL"),
        (ClientError({"Error": {"Code": "ModelTimeoutException"}}, "Stream"), "TECHNICAL"),
        (ClientError({"Error": {"Code": "ValidationException"}}, "Stream"), "UNKNOWN"),
        (ValueError("throttling timeout malformed illegal"), "UNKNOWN"),
    ],
)
def test_failure_reasons_use_types_and_codes_not_prose(error: Exception, category: str) -> None:
    assert failure_category(error) == category


def test_collector_preserves_mixed_reasons_and_unknown_continuations() -> None:
    outcomes = iter(
        [
            ModelThrottledException("busy"),
            ContextWindowOverflowException("overflow"),
            ValueError("unknown"),
            None,
            None,
        ]
    )

    class Model:
        async def stream(self) -> AsyncIterator[dict[str, Any]]:
            outcome = next(outcomes)
            if outcome is not None:
                raise outcome
            yield {}

    model = observe_model(Model(), "test")
    attempts: list[dict[str, str]] = []

    async def run() -> None:
        with collect_model_attempts(attempts, "CONTENT"):
            for _ in range(5):
                try:
                    async for _ in model.stream():
                        pass
                except Exception:
                    pass

    asyncio.run(run())
    assert [attempt.get("retryReason") for attempt in attempts] == [
        "CONTENT",
        "TECHNICAL",
        "CONTENT",
        "UNKNOWN",
        "UNKNOWN",
    ]


def test_native_sfn_reexecution_uses_only_known_session_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loaded = BedrockModel(model_id="test", region_name="eu-central-1")
    calls = 0

    async def stream(*args: Any, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ModelThrottledException("busy")
        yield {"messageStart": {"role": "assistant"}}
        yield {"contentBlockStart": {"contentBlockIndex": 0, "start": {}}}
        yield {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": "Ready."}}}
        yield {"contentBlockStop": {"contentBlockIndex": 0}}
        yield {"messageStop": {"stopReason": "end_turn"}}

    monkeypatch.setattr(loaded, "stream", stream)
    agent = Agent(
        model=observe_model(loaded, "test"),
        callback_handler=None,
        retry_strategy=ModelRetryStrategy(max_attempts=1, initial_delay=0, max_delay=0),
    )
    manager = Mock()
    monkeypatch.setattr(main, "get_or_create_agent", lambda *_: agent)

    first = json.loads(asyncio.run(main._run_turn(_request(), "session")))
    assert first["stopReason"] == "model_unavailable"
    # The existing session manager persists the structured state; a reconstructed agent
    # receives that state even if the Runtime process was replaced between SF retries.
    saved_state = agent.state.get()
    restored = Agent(
        model=loaded,
        state=saved_state,
        callback_handler=None,
    )
    monkeypatch.setattr(main, "get_or_create_agent", lambda *_: restored)
    second = json.loads(asyncio.run(main._run_turn(_request(), "session")))
    third = json.loads(asyncio.run(main._run_turn(_request(), "session")))
    assert [item.get("retryReason") for item in first["modelAttempts"]] == [None]
    assert [item.get("retryReason") for item in second["modelAttempts"]] == ["TECHNICAL"]
    assert [item.get("retryReason") for item in third["modelAttempts"]] == [None]

    restored.state.set(main._RETRY_STATE_KEY, saved_state[main._RETRY_STATE_KEY])
    other = _request(logicalTurnId="different-request")
    unrelated = json.loads(asyncio.run(main._run_turn(other, "session")))
    assert unrelated["modelAttempts"][0].get("retryReason") is None

    restored._session_manager = manager
    asyncio.run(main._record_unavailable_retry(restored, _request()))
    manager.sync_agent.assert_called_once_with(restored)
    messages = list(restored.messages)
    manager.sync_agent.side_effect = RuntimeError("memory sync failed")
    asyncio.run(main._record_unavailable_retry(restored, _request()))
    assert restored.messages == messages
    assert main._resume_retry_reason(restored, _request()) == "TECHNICAL"


def test_retry_state_failures_do_not_change_bridge_reason_or_raise() -> None:
    state = Mock()
    state.get.side_effect = RuntimeError("session state read failed")
    state.set.side_effect = RuntimeError("session state write failed")
    agent = Mock(state=state)
    assert main._resume_retry_reason(agent, _request(retryReason="CONTENT")) == "CONTENT"
    asyncio.run(main._record_unavailable_retry(agent, _request()))
    agent._session_manager.sync_agent.assert_not_called()


def test_hanging_retry_marker_sync_does_not_delay_unavailable_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loaded = BedrockModel(model_id="test", region_name="eu-central-1")

    async def stream(*args: Any, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        yield {"messageStart": {"role": "assistant"}}
        yield {"metadata": {"usage": {"inputTokens": 2, "outputTokens": 3}}}
        raise ModelThrottledException("busy")

    monkeypatch.setattr(loaded, "stream", stream)
    agent = Agent(
        model=observe_model(loaded, "test"),
        callback_handler=None,
        retry_strategy=ModelRetryStrategy(max_attempts=1, initial_delay=0, max_delay=0),
    )
    release = threading.Event()
    manager = Mock()
    manager.sync_agent.side_effect = lambda _: release.wait()
    agent._session_manager = manager
    monkeypatch.setattr(main, "get_or_create_agent", lambda *_: agent)
    monkeypatch.setattr(main, "_RETRY_PERSISTENCE_TIMEOUT_SECONDS", 0.02)

    async def run() -> dict[str, Any]:
        try:
            # Keep the loop running to assert response latency, then release the worker
            # before asyncio.run shuts down its executor.
            result: dict[str, Any] = json.loads(
                await asyncio.wait_for(main._run_turn(_request(timeoutSeconds=90), "session"), 0.5)
            )
            assert not release.is_set()
            return result
        finally:
            release.set()

    response = asyncio.run(run())
    assert response["stopReason"] == "model_unavailable"
    assert len(response["modelAttempts"]) == 1
    assert len(response["modelInvocations"]) == 1
    assert response["modelInvocations"][0]["inputTokens"] == 2
    manager.sync_agent.assert_called_once_with(agent)


def test_retry_marker_sync_is_skipped_when_response_budget_is_exhausted() -> None:
    agent = Mock()
    asyncio.run(
        main._record_unavailable_retry(agent, _request(timeoutSeconds=1), time.monotonic() - 2)
    )
    agent.state.set.assert_called_once()
    agent._session_manager.sync_agent.assert_not_called()
