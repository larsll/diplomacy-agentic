import asyncio
import json
import time
from collections.abc import AsyncIterator, Iterator
from copy import deepcopy
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock

import main
import pytest
from botocore.exceptions import ClientError, EventStreamError
from protocol import SCHEMA_VERSION, parse_request, response_json
from strands import Agent
from strands.hooks import AfterModelCallEvent, MessageAddedEvent
from strands.models import BedrockModel
from strands.session.file_session_manager import FileSessionManager
from strands.types.exceptions import (
    ConcurrencyException,
    MaxTokensReachedException,
    ModelThrottledException,
)
from year_window import DEFAULT_KEEP_YEARS, YearWindowConversationManager


def test_parse_request_accepts_harness_messages() -> None:
    messages = [{"role": "user", "content": [{"text": "Submit orders."}]}]
    request = parse_request(
        {
            "schemaVersion": SCHEMA_VERSION,
            "logicalTurnId": "turn-1",
            "messages": messages,
            "role": "FRANCE",
            "stage": "ORDERS",
            "actorId": "GAME-game-1-POWER-FRANCE",
        }
    )

    assert request.prompt == messages
    assert request.actor_id == "GAME-game-1-POWER-FRANCE"

    with pytest.raises(ValueError, match="messages must be a list of objects"):
        parse_request(
            {
                "schemaVersion": SCHEMA_VERSION,
                "logicalTurnId": "turn-1",
                "messages": "Submit orders.",
                "role": "FRANCE",
                "stage": "ORDERS",
                "actorId": "actor-1",
            }
        )


def test_response_json_uses_the_runtime_contract() -> None:
    response = json.loads(
        response_json(
            tool_calls=[{"id": "tool-1", "name": "submit_orders", "input": {"orders": []}}],
            text_output="",
            model_invocations=[],
        )
    )

    assert response == {
        "schemaVersion": SCHEMA_VERSION,
        "toolCalls": [{"id": "tool-1", "name": "submit_orders", "input": {"orders": []}}],
        "textOutput": "",
        "modelInvocations": [],
        "failedModelCalls": 0,
    }


def test_entrypoint_uses_the_runtime_session_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run_turn(_request: object, session_id: str) -> str:
        assert session_id == "runtime-session-1"
        return '{"toolCalls": [], "textOutput": "", "modelInvocations": []}'

    monkeypatch.setattr(main, "_run_turn", run_turn)

    assert asyncio.run(
        main.invoke(
            {
                "schemaVersion": SCHEMA_VERSION,
                "logicalTurnId": "turn-1",
                "prompt": "Submit orders.",
                "role": "FRANCE",
                "stage": "ORDERS",
                "actorId": "GAME-game-1-POWER-FRANCE",
            },
            Mock(session_id="runtime-session-1"),
        )
    ) == {"toolCalls": [], "textOutput": "", "modelInvocations": []}


def test_inline_tools_are_exposed_with_the_canonical_schemas(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "DIPLOMACY_TOOL_NAMES",
        "submit_orders,send_messages,end_negotiation,diary_entry,narrate",
    )
    schema_dir = Path(__file__).parents[3] / "lib" / "agents" / "schema"
    canonical = {
        definition["name"]: {"json": definition["inputSchema"]}
        for file_name in ("actions.json", "narrator_actions.json")
        for definition in json.loads((schema_dir / file_name).read_text(encoding="utf-8"))
    }

    tools = {tool.tool_spec["name"]: tool.tool_spec["inputSchema"] for tool in main._inline_tools()}

    assert tools == canonical


def test_inline_tools_are_returned_from_the_assistant_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DIPLOMACY_TOOL_NAMES", "send_messages,end_negotiation")
    messages = [
        {
            "role": "assistant",
            "content": [
                {
                    "toolUse": {
                        "toolUseId": "tool-1",
                        "name": "send_messages",
                        "input": {"messages": [{"to": "ENGLAND", "body": "Peace?"}]},
                    }
                },
                {
                    "toolUse": {
                        "toolUseId": "tool-2",
                        "name": "end_negotiation",
                        "input": {},
                    }
                },
            ],
        }
    ]

    assert main._has_inline_function_call(messages)
    assert main._inline_function_calls(messages) == [
        {
            "id": "tool-1",
            "name": "send_messages",
            "input": {"messages": [{"to": "ENGLAND", "body": "Peace?"}]},
        },
        {"id": "tool-2", "name": "end_negotiation", "input": {}},
    ]


def test_identifies_tool_result_continuation() -> None:
    message = {
        "role": "user",
        "content": [
            {
                "toolResult": {
                    "toolUseId": "tool-1",
                    "status": "success",
                    "content": [{"text": "Message delivered."}],
                }
            }
        ],
    }

    assert main._tool_result_message([message]) == message


def _tool_use_stream(tool_id: str, name: str) -> Iterator[dict[str, object]]:
    yield {"messageStart": {"role": "assistant"}}
    yield {
        "contentBlockStart": {
            "contentBlockIndex": 0,
            "start": {"toolUse": {"toolUseId": tool_id, "name": name}},
        }
    }
    yield {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"toolUse": {"input": "{}"}}}}
    yield {"contentBlockStop": {"contentBlockIndex": 0}}
    yield {"messageStop": {"stopReason": "tool_use"}}


def _tool_calling_agent(
    monkeypatch: pytest.MonkeyPatch, *tool_ids: str, name: str = "end_negotiation"
) -> Agent:
    """A factory-built agent whose model calls ``name`` once per request, using ``tool_ids``."""
    loaded = BedrockModel(model_id="test", region_name="eu-central-1")
    ids = iter(tool_ids)
    monkeypatch.setattr(
        loaded.client, "converse_stream", lambda **_: {"stream": _tool_use_stream(next(ids), name)}
    )
    monkeypatch.setattr(main, "load_model", lambda model_id, provider=None: loaded)
    monkeypatch.setattr(main, "get_memory_session_manager", lambda *_: None)
    monkeypatch.setenv("DIPLOMACY_ROLE", "GERMANY")
    monkeypatch.setenv("DIPLOMACY_TOOL_NAMES", "send_messages,end_negotiation")
    get_agent = main.agent_factory()
    monkeypatch.setattr(main, "get_or_create_agent", get_agent)
    return get_agent("session", "actor", "global.anthropic.claude-sonnet-5")  # type: ignore[no-any-return]


def _tool_result(tool_id: str) -> dict[str, Any]:
    return {
        "role": "user",
        "content": [
            {
                "toolResult": {
                    "toolUseId": tool_id,
                    "status": "success",
                    "content": [{"text": "Message delivered."}],
                }
            }
        ],
    }


def _continuation_request(tool_id: str, **extra: object) -> Any:
    return parse_request(
        _turn_payload(
            stage="NEGOTIATION",
            messages=[{"role": "user", "content": [{"text": "Negotiate."}]}, _tool_result(tool_id)],
            **extra,
        )
    )


def _negotiate_request() -> Any:
    return parse_request(
        _turn_payload(
            stage="NEGOTIATION",
            messages=[{"role": "user", "content": [{"text": "Negotiate."}]}],
        )
    )


def test_tool_result_continues_the_existing_agent_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = _tool_calling_agent(monkeypatch, "tool-1", "tool-2")

    first = json.loads(asyncio.run(main._run_turn(_negotiate_request(), "session")))
    second = json.loads(asyncio.run(main._run_turn(_continuation_request("tool-1"), "session")))

    assert first["toolCalls"] == [{"id": "tool-1", "name": "end_negotiation", "input": {}}]
    assert second["toolCalls"] == [{"id": "tool-2", "name": "end_negotiation", "input": {}}]
    assert [message["role"] for message in agent.messages] == [
        "user",
        "assistant",
        "user",
        "assistant",
    ]
    assert agent.messages[2]["content"] == _tool_result("tool-1")["content"]


def test_continuation_with_unmatched_tool_ids_is_rejected_and_leaves_the_history_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = _tool_calling_agent(monkeypatch, "tool-1", "tool-2")
    asyncio.run(main._run_turn(_negotiate_request(), "session"))
    history = deepcopy(agent.messages)

    with pytest.raises(ValueError, match="must match pending tool calls"):
        asyncio.run(main._run_turn(_continuation_request("other-id"), "session"))

    assert agent.messages == history
    # The agent is still usable: the correct result is accepted afterwards.
    retry = json.loads(asyncio.run(main._run_turn(_continuation_request("tool-1"), "session")))
    assert retry["toolCalls"] == [{"id": "tool-2", "name": "end_negotiation", "input": {}}]


def test_continuation_on_a_busy_agent_returns_agent_busy_without_touching_the_history(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = _tool_calling_agent(monkeypatch, "tool-1", "tool-2")
    release = asyncio.Event()

    async def hold_after_the_model_message(event: MessageAddedEvent) -> None:
        if event.message["role"] == "assistant":
            await release.wait()

    agent.add_hook(hold_after_the_model_message, MessageAddedEvent)

    async def scenario() -> tuple[dict[str, Any], list[Any]]:
        holder = asyncio.create_task(main._run_turn(_negotiate_request(), "session"))
        await asyncio.sleep(0.2)
        # The model's toolUse is already in the history while its bookkeeping is still running.
        assert main._has_inline_function_call(agent.messages[-1:])
        busy = json.loads(await main._run_turn(_continuation_request("tool-1"), "session"))
        history = deepcopy(agent.messages)
        release.set()
        await holder
        return busy, history

    busy, history = asyncio.run(scenario())

    assert busy["stopReason"] == "agent_busy"
    assert [message["role"] for message in history] == ["user", "assistant"]


def test_a_deadline_after_the_model_finished_keeps_its_tool_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = _tool_calling_agent(monkeypatch, "tool-1")
    monkeypatch.setattr(main, "_DEADLINE_MARGIN_SECONDS", 3)
    monkeypatch.setattr(main, "_POST_MODEL_MARGIN_SECONDS", 0)

    async def slow_bookkeeping(event: AfterModelCallEvent) -> None:
        # Past the soft deadline (1s) but within the extended one (timeoutSeconds).
        await asyncio.sleep(1.5)

    agent.add_hook(slow_bookkeeping, AfterModelCallEvent)
    request = parse_request(
        _turn_payload(
            stage="NEGOTIATION",
            messages=[{"role": "user", "content": [{"text": "Negotiate."}]}],
            timeoutSeconds=4,
        )
    )

    response = json.loads(asyncio.run(main._run_turn(request, "session")))

    assert "stopReason" not in response
    assert response["toolCalls"] == [{"id": "tool-1", "name": "end_negotiation", "input": {}}]


def test_a_deadline_while_persisting_the_model_message_keeps_its_tool_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = _tool_calling_agent(monkeypatch, "tool-1")
    monkeypatch.setattr(main, "_DEADLINE_MARGIN_SECONDS", 1)
    monkeypatch.setattr(main, "_POST_MODEL_MARGIN_SECONDS", 0)

    async def stuck_persistence(event: MessageAddedEvent) -> None:
        if event.message["role"] == "assistant":
            await asyncio.sleep(10)

    agent.add_hook(stuck_persistence, MessageAddedEvent)
    request = parse_request(
        _turn_payload(
            stage="NEGOTIATION",
            messages=[{"role": "user", "content": [{"text": "Negotiate."}]}],
            timeoutSeconds=2,
        )
    )

    started = time.monotonic()
    response = json.loads(asyncio.run(main._run_turn(request, "session")))

    assert time.monotonic() - started < 5
    assert "stopReason" not in response
    assert response["toolCalls"] == [{"id": "tool-1", "name": "end_negotiation", "input": {}}]


def test_an_unregistered_tool_name_is_returned_so_the_caller_can_answer_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = _tool_calling_agent(monkeypatch, "tool-1", name="make_coffee")

    response = json.loads(asyncio.run(main._run_turn(_negotiate_request(), "session")))

    assert response["toolCalls"] == [{"id": "tool-1", "name": "make_coffee", "input": {}}]
    assert main._has_inline_function_call(agent.messages[-1:])
    confirmation = parse_request(
        _turn_payload(
            stage="CONFIRMATION",
            messages=[agent.messages[-1], _tool_result("tool-1")],
        )
    )
    json.loads(asyncio.run(main._run_turn(confirmation, "session")))
    assert agent.messages[-1]["content"] == _tool_result("tool-1")["content"]


def _narrator_agent(
    monkeypatch: pytest.MonkeyPatch, seen: list[list[dict[str, Any]]], *, fail_first: bool = False
) -> Agent:
    """A factory-built narrator whose model records the messages each call receives."""
    loaded = BedrockModel(model_id="test", region_name="eu-central-1")
    calls = 0

    def converse_stream(**kwargs: Any) -> dict[str, object]:
        nonlocal calls
        calls += 1
        seen.append(deepcopy(kwargs["messages"]))
        if fail_first and calls == 1:
            raise ClientError(
                {"Error": {"Code": "ServiceUnavailableException", "Message": "unavailable"}},
                "ConverseStream",
            )
        return {"stream": _tool_use_stream(f"narrate-{calls}", "narrate")}

    def no_session(*_: object) -> None:
        raise AssertionError("the narrator must not persist a session")

    monkeypatch.setattr(loaded.client, "converse_stream", converse_stream)
    monkeypatch.setattr(main, "load_model", lambda model_id, provider=None: loaded)
    monkeypatch.setattr(main, "get_memory_session_manager", no_session)
    monkeypatch.setenv("DIPLOMACY_ROLE", "NARRATOR")
    monkeypatch.setenv("DIPLOMACY_TOOL_NAMES", "narrate")
    get_agent = main.agent_factory()
    monkeypatch.setattr(main, "get_or_create_agent", get_agent)
    return get_agent("session", "NARRATOR", "global.anthropic.claude-sonnet-5")  # type: ignore[no-any-return]


def _narrate_request(prompt: str | list[dict[str, Any]], **extra: object) -> Any:
    messages = (
        [{"role": "user", "content": [{"text": prompt}]}] if isinstance(prompt, str) else prompt
    )
    return parse_request(
        _turn_payload(role="NARRATOR", stage="NARRATOR", actorId="NARRATOR", messages=messages)
        | extra
    )


def test_narrator_history_does_not_grow_across_seasons(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[list[dict[str, Any]]] = []
    agent = _narrator_agent(monkeypatch, seen)

    for season in range(6):
        response = json.loads(
            asyncio.run(main._run_turn(_narrate_request(f"Recap season {season}."), "session"))
        )
        assert [call["name"] for call in response["toolCalls"]] == ["narrate"]
        # The confirmation after a successful narration records nothing.
        confirmation = parse_request(
            _turn_payload(
                role="NARRATOR",
                stage="CONFIRMATION",
                actorId="NARRATOR",
                messages=[agent.messages[-1], _tool_result(response["toolCalls"][0]["id"])],
            )
        )
        assert json.loads(asyncio.run(main._run_turn(confirmation, "session")))["toolCalls"] == []

    assert [len(messages) for messages in seen] == [1] * 6
    assert [messages[0]["content"][0]["text"] for messages in seen] == [
        f"Recap season {season}." for season in range(6)
    ]


def test_narrator_retry_replays_its_context_and_reports_only_the_new_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[list[dict[str, Any]]] = []
    _narrator_agent(monkeypatch, seen)
    first = json.loads(asyncio.run(main._run_turn(_narrate_request("Recap."), "session")))
    replay = [
        {"role": "user", "content": [{"text": "Recap."}]},
        {
            "role": "assistant",
            "content": [{"toolUse": {"toolUseId": "narrate-1", "name": "narrate", "input": {}}}],
        },
        _tool_result("narrate-1"),
    ]

    second = json.loads(asyncio.run(main._run_turn(_narrate_request(replay), "session")))

    assert [message["role"] for message in seen[1]] == ["user", "assistant", "user"]
    assert first["toolCalls"][0]["id"] == "narrate-1"
    assert [call["id"] for call in second["toolCalls"]] == ["narrate-2"]


def test_a_failed_narration_leaves_nothing_behind_for_the_next_season(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[list[dict[str, Any]]] = []
    _narrator_agent(monkeypatch, seen, fail_first=True)

    failed = json.loads(asyncio.run(main._run_turn(_narrate_request("Season 1."), "session")))
    next_season = json.loads(asyncio.run(main._run_turn(_narrate_request("Season 2."), "session")))

    assert failed["stopReason"] == "model_unavailable"
    assert [call["name"] for call in next_season["toolCalls"]] == ["narrate"]
    assert [messages[0]["content"][0]["text"] for messages in seen] == ["Season 1.", "Season 2."]
    assert [len(messages) for messages in seen] == [1, 1]


def test_confirmation_persists_result_without_generating(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    call = {
        "role": "assistant",
        "content": [{"toolUse": {"toolUseId": "t1", "name": "submit_orders", "input": {}}}],
    }
    result = {
        "role": "user",
        "content": [
            {
                "toolResult": {
                    "toolUseId": "t1",
                    "status": "success",
                    "content": [{"text": "Orders accepted."}],
                }
            }
        ],
    }
    agent = Mock(messages=[call], _append_messages=AsyncMock())
    monkeypatch.setattr(main, "get_or_create_agent", lambda *_: agent)
    request = parse_request(
        {
            "schemaVersion": SCHEMA_VERSION,
            "logicalTurnId": "confirm",
            "role": "AUSTRIA",
            "stage": "CONFIRMATION",
            "actorId": "actor",
            "messages": [call, result],
        }
    )

    response = json.loads(asyncio.run(main._run_turn(request, "session")))

    agent._append_messages.assert_awaited_once_with(result)
    agent.stream_async.assert_not_called()
    assert response["toolCalls"] == []
    assert response["modelInvocations"] == []


def _turn_payload(**extra: object) -> dict[str, object]:
    return {
        "schemaVersion": SCHEMA_VERSION,
        "logicalTurnId": "turn",
        "role": "GERMANY",
        "stage": "ORDERS",
        "actorId": "actor",
        "prompt": "Submit orders.",
        **extra,
    }


@pytest.mark.parametrize(
    ("payload_model", "expected_model"),
    [
        ({"modelId": "global.openai.gpt-5.6-terra"}, "global.openai.gpt-5.6-terra"),
        ({}, "global.anthropic.claude-sonnet-5"),
    ],
)
def test_request_model_selects_the_agent_model(
    monkeypatch: pytest.MonkeyPatch, payload_model: dict[str, str], expected_model: str
) -> None:
    selected: list[str] = []
    agent = Mock(messages=[], _append_messages=AsyncMock())

    async def no_events(_prompt: object, **_: object) -> AsyncIterator[dict[str, object]]:
        return
        yield

    agent.stream_async = no_events

    def get_agent(
        _session: str,
        _actor: str,
        model_id: str,
        _provider: str | None = None,
        _additional_instructions: str | None = None,
        _reasoning_level: str | None = None,
        _reasoning_params: dict[str, Any] | None = None,
    ) -> Mock:
        selected.append(model_id)
        return agent

    monkeypatch.setattr(main, "get_or_create_agent", get_agent)

    asyncio.run(main._run_turn(parse_request(_turn_payload(**payload_model)), "session"))

    assert selected == [expected_model]


def test_parse_request_rejects_an_empty_model_id() -> None:
    with pytest.raises(ValueError, match="modelId"):
        parse_request(_turn_payload(modelId=""))


@pytest.mark.parametrize(
    "error",
    [
        EventStreamError(
            {"Error": {"Code": "serviceUnavailableException", "Message": "unavailable"}},
            "ConverseStream",
        ),
        ClientError(
            {"Error": {"Code": "ServiceUnavailableException", "Message": "unavailable"}},
            "ConverseStream",
        ),
        ClientError({"Error": {"Code": "ModelNotReadyException", "Message": "x"}}, "Converse"),
        ModelThrottledException("throttled"),
    ],
)
def test_transient_model_errors_are_reported_as_unavailable(error: Exception) -> None:
    assert main._is_model_unavailable(error)


@pytest.mark.parametrize(
    "error",
    [
        ClientError({"Error": {"Code": "ValidationException", "Message": "bad"}}, "Converse"),
        ClientError({"Error": {"Code": "AccessDeniedException", "Message": "no"}}, "Converse"),
        RuntimeError("bug"),
    ],
)
def test_permanent_errors_are_not_reported_as_unavailable(error: Exception) -> None:
    assert not main._is_model_unavailable(error)


def test_real_strands_unavailable_stream_resumes_without_duplicating_the_prompt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loaded = BedrockModel(model_id="test", region_name="eu-central-1")
    calls = 0

    async def stream(
        messages: object, *args: object, **kwargs: object
    ) -> AsyncIterator[dict[str, object]]:
        nonlocal calls
        calls += 1
        yield {"messageStart": {"role": "assistant"}}
        if calls == 1:
            raise EventStreamError(
                {"Error": {"Code": "serviceUnavailableException", "Message": "unavailable"}},
                "ConverseStream",
            )
        yield {"contentBlockStart": {"contentBlockIndex": 0, "start": {}}}
        yield {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": "Ready."}}}
        yield {"contentBlockStop": {"contentBlockIndex": 0}}
        yield {"messageStop": {"stopReason": "end_turn"}}

    monkeypatch.setattr(loaded, "stream", stream)
    agent = Agent(model=loaded, checkpointing=True, callback_handler=None)
    monkeypatch.setattr(main, "get_or_create_agent", lambda *_: agent)
    request = parse_request(
        _turn_payload(messages=[{"role": "user", "content": [{"text": "Negotiate."}]}])
    )

    first = json.loads(asyncio.run(main._run_turn(request, "session")))
    second = json.loads(asyncio.run(main._run_turn(request, "session")))

    assert first["stopReason"] == "model_unavailable"
    assert "stopReason" not in second
    assert second["textOutput"] == "Ready."
    assert calls == 2
    assert [message["role"] for message in agent.messages] == ["user", "assistant"]


def _run_stalled_turn_then_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Agent, dict[str, Any], dict[str, Any], float]:
    loaded = BedrockModel(model_id="test", region_name="eu-central-1")
    calls = 0

    def stalled_stream() -> Iterator[dict[str, object]]:
        yield {"messageStart": {"role": "assistant"}}
        time.sleep(3)

    def answered_stream() -> Iterator[dict[str, object]]:
        yield {"messageStart": {"role": "assistant"}}
        yield {"contentBlockStart": {"contentBlockIndex": 0, "start": {}}}
        yield {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": "Ready."}}}
        yield {"contentBlockStop": {"contentBlockIndex": 0}}
        yield {"messageStop": {"stopReason": "end_turn"}}

    def converse_stream(**_: object) -> dict[str, object]:
        nonlocal calls
        calls += 1
        return {"stream": stalled_stream() if calls == 1 else answered_stream()}

    monkeypatch.setattr(loaded.client, "converse_stream", converse_stream)
    monkeypatch.setattr(main, "_DEADLINE_MARGIN_SECONDS", 0)
    agent = Agent(model=loaded, checkpointing=True, callback_handler=None, retry_strategy=None)
    monkeypatch.setattr(main, "get_or_create_agent", lambda *_: agent)
    request = parse_request(
        _turn_payload(
            messages=[{"role": "user", "content": [{"text": "Negotiate."}]}], timeoutSeconds=1
        )
    )

    started = time.monotonic()
    first = json.loads(asyncio.run(main._run_turn(request, "session")))
    second = json.loads(asyncio.run(main._run_turn(request, "session")))
    return agent, first, second, time.monotonic() - started


def test_stalled_model_stream_is_cancelled_at_the_caller_deadline_and_session_recovers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, first, second, elapsed = _run_stalled_turn_then_retry(monkeypatch)

    assert first["stopReason"] == "deadline_exceeded"
    assert elapsed < 6
    assert "stopReason" not in second
    assert second["textOutput"] == "Ready."


def test_retry_after_a_cancelled_stream_does_not_duplicate_the_prompt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent, _, _, _ = _run_stalled_turn_then_retry(monkeypatch)

    prompts = [m for m in agent.messages if m["role"] == "user"]
    assert len(prompts) == 1
    assert "Cancelled by user" not in json.dumps(agent.messages)


def test_silent_model_stream_is_cancelled_at_the_deadline_and_frees_the_agent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loaded = BedrockModel(model_id="test", region_name="eu-central-1")
    calls = 0

    async def stream(*_: object, **__: object) -> AsyncIterator[dict[str, object]]:
        nonlocal calls
        calls += 1
        yield {"messageStart": {"role": "assistant"}}
        if calls == 1:
            # Headers received, then nothing: only a hard cancel can end this stream.
            await asyncio.Event().wait()
        yield {"contentBlockStart": {"contentBlockIndex": 0, "start": {}}}
        yield {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": "Ready."}}}
        yield {"contentBlockStop": {"contentBlockIndex": 0}}
        yield {"messageStop": {"stopReason": "end_turn"}}

    monkeypatch.setattr(loaded, "stream", stream)
    monkeypatch.setattr(main, "_DEADLINE_MARGIN_SECONDS", 0)
    agent = Agent(model=loaded, checkpointing=True, callback_handler=None, retry_strategy=None)
    monkeypatch.setattr(main, "get_or_create_agent", lambda *_: agent)
    request = parse_request(
        _turn_payload(
            messages=[{"role": "user", "content": [{"text": "Negotiate."}]}], timeoutSeconds=1
        )
    )

    started = time.monotonic()
    first = json.loads(asyncio.run(main._run_turn(request, "session")))
    elapsed = time.monotonic() - started
    second = json.loads(asyncio.run(main._run_turn(request, "session")))

    assert first["stopReason"] == "deadline_exceeded"
    assert elapsed < 3
    assert "stopReason" not in second
    assert second["textOutput"] == "Ready."


def test_busy_session_agent_is_not_reported_as_model_unavailable() -> None:
    assert not main._is_model_unavailable(ConcurrencyException("busy"))


def test_concurrent_request_on_a_busy_agent_returns_agent_busy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loaded = BedrockModel(model_id="test", region_name="eu-central-1")

    async def stream(*_: object, **__: object) -> AsyncIterator[dict[str, object]]:
        yield {"messageStart": {"role": "assistant"}}
        await asyncio.Event().wait()

    monkeypatch.setattr(loaded, "stream", stream)
    monkeypatch.setattr(main, "_DEADLINE_MARGIN_SECONDS", 0)
    agent = Agent(model=loaded, checkpointing=True, callback_handler=None, retry_strategy=None)
    monkeypatch.setattr(main, "get_or_create_agent", lambda *_: agent)
    request = parse_request(
        _turn_payload(
            messages=[{"role": "user", "content": [{"text": "Negotiate."}]}], timeoutSeconds=1
        )
    )

    async def scenario() -> tuple[dict[str, Any], dict[str, Any]]:
        holder = asyncio.create_task(main._run_turn(request, "session"))
        await asyncio.sleep(0.2)
        busy = json.loads(await main._run_turn(request, "session"))
        return busy, json.loads(await holder)

    busy, holder = asyncio.run(scenario())

    assert busy["stopReason"] == "agent_busy"
    assert busy["toolCalls"] == []
    assert busy["failedModelCalls"] == 0
    assert holder["stopReason"] == "deadline_exceeded"


@pytest.mark.parametrize("value", [0, -5, True, "90", 1.5])
def test_parse_request_rejects_invalid_timeout_seconds(value: object) -> None:
    with pytest.raises(ValueError, match="timeoutSeconds"):
        parse_request(_turn_payload(timeoutSeconds=value))


def test_parse_request_accepts_timeout_seconds() -> None:
    assert parse_request(_turn_payload(timeoutSeconds=90)).timeout_seconds == 90


def test_reasoning_request_and_session_binding(monkeypatch: pytest.MonkeyPatch) -> None:
    params = {"reasoning": {"effort": "high"}}
    request = parse_request(_turn_payload(reasoningLevel="high", reasoningParams=params))
    assert request.reasoning_level == "high"
    assert request.reasoning_params == params
    with pytest.raises(ValueError, match="reasoningLevel"):
        parse_request(_turn_payload(reasoningLevel=""))
    with pytest.raises(ValueError, match="reasoningParams"):
        parse_request(_turn_payload(reasoningParams={}))

    monkeypatch.setattr(main, "load_model", lambda *args: Mock())
    monkeypatch.setattr(main, "get_memory_session_manager", lambda *_: None)
    monkeypatch.setattr(main, "Agent", lambda **_: Mock())
    monkeypatch.setenv("DIPLOMACY_ROLE", "GERMANY")
    monkeypatch.setenv("DIPLOMACY_TOOL_NAMES", "submit_orders")
    get_agent = main.agent_factory()
    first = get_agent(
        "session", "actor", "global.openai.gpt-5.6-terra", "bedrock-runtime", None, "high", params
    )
    assert (
        get_agent(
            "session",
            "actor",
            "global.openai.gpt-5.6-terra",
            "bedrock-runtime",
            None,
            "high",
            params,
        )
        is first
    )
    with pytest.raises(ValueError, match="different reasoning"):
        get_agent(
            "session",
            "actor",
            "global.openai.gpt-5.6-terra",
            "bedrock-runtime",
            None,
            "low",
            params,
        )
    with pytest.raises(ValueError, match="different reasoning"):
        get_agent(
            "session", "actor", "global.openai.gpt-5.6-terra", "bedrock-runtime", None, "high", {}
        )


def test_session_agent_is_bound_to_its_first_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "load_model", lambda model_id, provider=None: Mock(name=model_id))
    monkeypatch.setattr(main, "get_memory_session_manager", lambda *_: None)
    monkeypatch.setattr(main, "Agent", lambda **_: Mock())
    monkeypatch.setenv("DIPLOMACY_ROLE", "GERMANY")
    monkeypatch.setenv("DIPLOMACY_TOOL_NAMES", "submit_orders")
    get_agent = main.agent_factory()

    first = get_agent("session", "actor", "global.openai.gpt-5.6-terra")

    assert get_agent("session", "actor", "global.openai.gpt-5.6-terra") is first
    with pytest.raises(ValueError, match="bound to model"):
        get_agent("session", "actor", "global.anthropic.claude-sonnet-5")


def test_factory_agent_applies_the_requested_memory_window_and_checkpoints(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loaded = BedrockModel(model_id="test", region_name="eu-central-1")

    def answered_stream() -> Iterator[dict[str, object]]:
        yield {"messageStart": {"role": "assistant"}}
        yield {"contentBlockStart": {"contentBlockIndex": 0, "start": {}}}
        yield {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": "Ready."}}}
        yield {"contentBlockStop": {"contentBlockIndex": 0}}
        yield {"messageStop": {"stopReason": "end_turn"}}

    monkeypatch.setattr(loaded.client, "converse_stream", lambda **_: {"stream": answered_stream()})
    monkeypatch.setattr(main, "load_model", lambda model_id, provider=None: loaded)
    monkeypatch.setattr(main, "get_memory_session_manager", lambda *_: None)
    monkeypatch.setenv("DIPLOMACY_ROLE", "GERMANY")
    monkeypatch.setenv("DIPLOMACY_TOOL_NAMES", "submit_orders")
    get_agent = main.agent_factory()
    monkeypatch.setattr(main, "get_or_create_agent", get_agent)

    def run(**extra: object) -> None:
        request = parse_request(
            _turn_payload(messages=[{"role": "user", "content": [{"text": "Hi."}]}], **extra)
        )
        asyncio.run(main._run_turn(request, "session"))

    agent = get_agent("session", "actor", "global.anthropic.claude-sonnet-5")

    assert isinstance(agent.conversation_manager, YearWindowConversationManager)
    assert agent._checkpointing is True
    assert agent.conversation_manager.keep_years == DEFAULT_KEEP_YEARS

    run(memoryWindowYears=2)
    assert agent.conversation_manager.keep_years == 2

    run()
    assert agent.conversation_manager.keep_years == DEFAULT_KEEP_YEARS


def test_a_year_rollover_through_run_turn_trims_to_the_requested_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loaded = BedrockModel(model_id="test", region_name="eu-central-1")

    def answered_stream() -> Iterator[dict[str, object]]:
        yield {"messageStart": {"role": "assistant"}}
        yield {"contentBlockStart": {"contentBlockIndex": 0, "start": {}}}
        yield {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": "Ready."}}}
        yield {"contentBlockStop": {"contentBlockIndex": 0}}
        yield {"messageStop": {"stopReason": "end_turn"}}

    monkeypatch.setattr(loaded.client, "converse_stream", lambda **_: {"stream": answered_stream()})
    monkeypatch.setattr(main, "load_model", lambda model_id, provider=None: loaded)
    monkeypatch.setattr(main, "get_memory_session_manager", lambda *_: None)
    monkeypatch.setenv("DIPLOMACY_ROLE", "GERMANY")
    monkeypatch.setenv("DIPLOMACY_TOOL_NAMES", "submit_orders")
    get_agent = main.agent_factory()
    monkeypatch.setattr(main, "get_or_create_agent", get_agent)

    for year in (1901, 1902, 1903):
        prompt = f"{year}-SPRING-MOVEMENT Orders."
        request = parse_request(
            _turn_payload(
                messages=[{"role": "user", "content": [{"text": prompt}]}], memoryWindowYears=1
            )
        )
        asyncio.run(main._run_turn(request, "session"))

    agent = get_agent("session", "actor", "global.anthropic.claude-sonnet-5")
    prompts = [m["content"][0]["text"] for m in agent.messages if m["role"] == "user"]
    assert prompts == ["1902-SPRING-MOVEMENT Orders.", "1903-SPRING-MOVEMENT Orders."]
    assert agent.conversation_manager.removed_message_count == 2


def test_truncation_returns_usage_but_never_partial_tool_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class TruncatedAgent:
        messages: list[dict[str, object]] = []

        async def stream_async(
            self, prompt: object, **_: object
        ) -> AsyncIterator[dict[str, object]]:
            self.messages.append(
                {
                    "role": "assistant",
                    "content": [
                        {
                            "toolUse": {
                                "toolUseId": "partial",
                                "name": "submit_orders",
                                "input": {"orders": []},
                            }
                        }
                    ],
                }
            )
            yield {
                "event": {
                    "metadata": {
                        "usage": {"inputTokens": 21430, "outputTokens": 4096},
                    }
                }
            }
            raise MaxTokensReachedException("maximum token limit")

    monkeypatch.setattr(main, "get_or_create_agent", lambda *_: TruncatedAgent())
    request = parse_request(
        {
            "schemaVersion": SCHEMA_VERSION,
            "logicalTurnId": "diary",
            "role": "AUSTRIA",
            "stage": "TURN",
            "actorId": "actor",
            "prompt": "Record diary.",
        }
    )

    response = json.loads(asyncio.run(main._run_turn(request, "session")))

    assert response["stopReason"] == "max_tokens"
    assert response["toolCalls"] == []
    assert response["modelInvocations"][0]["outputTokens"] == 4096
    assert response["modelInvocations"][0]["inputTokens"] == 21430


def test_tool_call_is_returned_when_the_history_shrank_during_the_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class ShrinkingAgent:
        messages: list[dict[str, object]] = [
            {"role": "user", "content": [{"text": str(index)}]} for index in range(4)
        ]

        async def stream_async(
            self, prompt: object, **_: object
        ) -> AsyncIterator[dict[str, object]]:
            self.messages[:] = [
                {
                    "role": "assistant",
                    "content": [
                        {
                            "toolUse": {
                                "toolUseId": "tool-1",
                                "name": "diary_entry",
                                "input": {"summary": "s", "plan": "p"},
                            }
                        }
                    ],
                }
            ]
            yield {"event": {"metadata": {"usage": {"inputTokens": 1, "outputTokens": 1}}}}

    monkeypatch.setattr(main, "get_or_create_agent", lambda *_: ShrinkingAgent())
    request = parse_request(
        {
            "schemaVersion": SCHEMA_VERSION,
            "logicalTurnId": "diary",
            "role": "ITALY",
            "stage": "TURN",
            "actorId": "actor",
            "prompt": "Record diary.",
        }
    )

    response = json.loads(asyncio.run(main._run_turn(request, "session")))

    assert response["toolCalls"] == [
        {"id": "tool-1", "name": "diary_entry", "input": {"summary": "s", "plan": "p"}}
    ]


def test_real_strands_stream_preserves_truncated_usage_and_can_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loaded = BedrockModel(model_id="test", region_name="eu-central-1")
    calls = 0

    async def stream(
        messages: object, *args: object, **kwargs: object
    ) -> AsyncIterator[dict[str, object]]:
        nonlocal calls
        calls += 1
        yield {"messageStart": {"role": "assistant"}}
        yield {"contentBlockStart": {"contentBlockIndex": 0, "start": {}}}
        yield {
            "contentBlockDelta": {
                "contentBlockIndex": 0,
                "delta": {"reasoningContent": {"signature": "opaque-test-signature"}},
            }
        }
        yield {"contentBlockStop": {"contentBlockIndex": 0}}
        yield {"messageStop": {"stopReason": "max_tokens"}}
        yield {
            "metadata": {
                "usage": {
                    "inputTokens": 2,
                    "outputTokens": 4096,
                    "cacheReadInputTokens": 17375,
                    "cacheWriteInputTokens": 4053,
                },
                "metrics": {"latencyMs": 47822},
            }
        }

    monkeypatch.setattr(loaded, "stream", stream)
    agent = Agent(model=loaded, checkpointing=True, callback_handler=None)
    monkeypatch.setattr(main, "get_or_create_agent", lambda *_: agent)
    request = parse_request(
        {
            "schemaVersion": SCHEMA_VERSION,
            "logicalTurnId": "diary",
            "role": "AUSTRIA",
            "stage": "TURN",
            "actorId": "actor",
            "prompt": "Record diary.",
        }
    )

    first = json.loads(asyncio.run(main._run_turn(request, "session")))
    second = json.loads(asyncio.run(main._run_turn(request, "session")))

    assert calls == 2
    for response in (first, second):
        assert response["stopReason"] == "max_tokens"
        assert response["toolCalls"] == []
        assert response["textOutput"] == ""
        assert response["modelInvocations"][0]["inputTokens"] == 21430
        assert response["modelInvocations"][0]["outputTokens"] == 4096
        assert response["modelInvocations"][0]["latencyMs"] == 47822
    assert (
        first["modelInvocations"][0]["invocationId"]
        != (second["modelInvocations"][0]["invocationId"])
    )


def test_real_strands_confirmation_survives_session_reload_without_generation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    loaded = BedrockModel(model_id="test", region_name="eu-central-1")
    histories: list[Any] = []

    async def stream(
        messages: object, *args: object, **kwargs: object
    ) -> AsyncIterator[dict[str, object]]:
        histories.append(deepcopy(messages))
        yield {"messageStart": {"role": "assistant"}}
        yield {
            "contentBlockStart": {
                "contentBlockIndex": 0,
                "start": {
                    "toolUse": {
                        "toolUseId": f"tool-{len(histories)}",
                        "name": "submit_orders",
                    }
                },
            }
        }
        yield {
            "contentBlockDelta": {
                "contentBlockIndex": 0,
                "delta": {"toolUse": {"input": '{"orders":[]}'}},
            }
        }
        yield {"contentBlockStop": {"contentBlockIndex": 0}}
        yield {"messageStop": {"stopReason": "tool_use"}}

    monkeypatch.setattr(loaded, "stream", stream)

    def new_agent() -> Agent:
        return Agent(
            model=loaded,
            checkpointing=True,
            callback_handler=None,
            session_manager=FileSessionManager("test-session", storage_dir=str(tmp_path)),
        )

    agent = new_agent()
    monkeypatch.setattr(main, "get_or_create_agent", lambda *_: agent)
    request = parse_request(
        {
            "schemaVersion": SCHEMA_VERSION,
            "logicalTurnId": "orders",
            "role": "AUSTRIA",
            "stage": "TURN",
            "actorId": "actor",
            "prompt": "Submit orders.",
        }
    )
    response = json.loads(asyncio.run(main._run_turn(request, "session")))
    assert response["toolCalls"][0]["id"] == "tool-1"
    result_message = {
        "role": "user",
        "content": [
            {
                "toolResult": {
                    "toolUseId": "tool-1",
                    "status": "success",
                    "content": [{"text": "Orders accepted."}],
                }
            }
        ],
    }
    confirmation = parse_request(
        {
            "schemaVersion": SCHEMA_VERSION,
            "logicalTurnId": "confirm",
            "role": "AUSTRIA",
            "stage": "CONFIRMATION",
            "actorId": "actor",
            "messages": [result_message],
        }
    )
    asyncio.run(main._run_turn(confirmation, "session"))
    assert len(histories) == 1

    agent = new_agent()
    assert agent.messages[-1] == result_message
    confirmation = parse_request(
        {
            "schemaVersion": SCHEMA_VERSION,
            "logicalTurnId": "confirm",
            "role": "AUSTRIA",
            "stage": "CONFIRMATION",
            "actorId": "actor",
            "messages": [{"role": "user", "content": result_message["content"]}],
        }
    )
    asyncio.run(main._run_turn(confirmation, "session"))
    assert len(histories) == 1
    json.loads(asyncio.run(main._run_turn(request, "session")))
    assert len(histories) == 2
    assert histories[1][-2]["content"] == result_message["content"]
    assert "Tool was interrupted." not in json.dumps(histories[1])


def test_unrelated_runtime_exception_is_not_masked(monkeypatch: pytest.MonkeyPatch) -> None:
    class BrokenAgent:
        messages: list[dict[str, object]] = []

        async def stream_async(self, prompt: object, **_: object) -> AsyncIterator[object]:
            raise RuntimeError("Unexpected failure")
            yield

    monkeypatch.setattr(main, "get_or_create_agent", lambda *_: BrokenAgent())
    request = parse_request(
        {
            "schemaVersion": SCHEMA_VERSION,
            "logicalTurnId": "diary",
            "role": "AUSTRIA",
            "stage": "TURN",
            "actorId": "actor",
            "prompt": "Record diary.",
        }
    )

    with pytest.raises(RuntimeError, match="Unexpected failure"):
        asyncio.run(main._run_turn(request, "session"))


@pytest.mark.parametrize("case", ["no-result", "no-pending", "wrong-id", "duplicate-id"])
def test_confirmation_rejects_invalid_or_unmatched_results_without_generating(
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    call = {
        "role": "assistant",
        "content": [
            {
                "toolUse": {
                    "toolUseId": "t1",
                    "name": "submit_orders",
                    "input": {},
                }
            }
        ],
    }
    result = {
        "toolResult": {
            "toolUseId": "wrong" if case == "wrong-id" else "t1",
            "status": "success",
            "content": [{"text": "Orders accepted."}],
        }
    }
    messages = (
        [{"role": "user", "content": [{"text": "not a result"}]}]
        if case == "no-result"
        else [{"role": "user", "content": [result, result] if case == "duplicate-id" else [result]}]
    )
    agent = Mock(
        messages=[] if case == "no-pending" else [call],
        _append_messages=AsyncMock(),
    )
    monkeypatch.setattr(main, "get_or_create_agent", lambda *_: agent)
    request = parse_request(
        {
            "schemaVersion": SCHEMA_VERSION,
            "logicalTurnId": "confirm",
            "role": "AUSTRIA",
            "stage": "CONFIRMATION",
            "actorId": "actor",
            "messages": messages,
        }
    )

    with pytest.raises(ValueError, match="Confirmation"):
        asyncio.run(main._run_turn(request, "session"))

    agent._append_messages.assert_not_called()
    agent.stream_async.assert_not_called()


def test_memory_window_years_is_parsed_and_defaults_to_none() -> None:
    assert parse_request(_turn_payload(memoryWindowYears=3)).memory_window_years == 3
    assert parse_request(_turn_payload()).memory_window_years is None


@pytest.mark.parametrize("value", [0, -1, 2.5, "3", True])
def test_parse_request_rejects_an_invalid_memory_window(value: object) -> None:
    with pytest.raises(ValueError, match="memoryWindowYears"):
        parse_request(_turn_payload(memoryWindowYears=value))


def test_additional_instructions_are_parsed_and_default_to_none() -> None:
    request = parse_request(_turn_payload(additionalInstructions="Be bold."))

    assert request.additional_instructions == "Be bold."
    assert parse_request(_turn_payload()).additional_instructions is None


@pytest.mark.parametrize("value", ["", "   ", 3, "x" * 5001])
def test_parse_request_rejects_invalid_additional_instructions(value: object) -> None:
    with pytest.raises(ValueError, match="additionalInstructions"):
        parse_request(_turn_payload(additionalInstructions=value))


def test_factory_builds_each_session_prompt_from_its_own_instructions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loaded = BedrockModel(model_id="test", region_name="eu-central-1")
    monkeypatch.setattr(main, "load_model", lambda model_id, provider=None: loaded)
    monkeypatch.setattr(main, "get_memory_session_manager", lambda *_: None)
    monkeypatch.setenv("DIPLOMACY_ROLE", "GERMANY")
    monkeypatch.setenv("DIPLOMACY_TOOL_NAMES", "submit_orders")
    model_id = "global.anthropic.claude-sonnet-5"
    get_agent = main.agent_factory()

    first = get_agent("game-1", "actor", model_id, None, "Prefer the north.")
    other_game = get_agent("game-2", "actor", model_id, None, "Prefer the south.")

    assert "Prefer the north." in first.system_prompt
    assert "Prefer the north." not in other_game.system_prompt
    assert get_agent("game-1", "actor", model_id, None, "Prefer the north.") is first
    with pytest.raises(ValueError, match="additional instructions"):
        get_agent("game-1", "actor", model_id, None, "Prefer the south.")


def test_memory_window_is_passed_as_invocation_state(monkeypatch: pytest.MonkeyPatch) -> None:
    received: list[object] = []
    agent = Mock(messages=[], _append_messages=AsyncMock())

    async def no_events(
        _prompt: object, invocation_state: dict[str, object], **_: object
    ) -> AsyncIterator[dict[str, object]]:
        received.append(invocation_state.get("memory_window_years"))
        return
        yield

    agent.stream_async = no_events
    monkeypatch.setattr(main, "get_or_create_agent", lambda *_: agent)

    asyncio.run(main._run_turn(parse_request(_turn_payload(memoryWindowYears=2)), "session"))
    asyncio.run(main._run_turn(parse_request(_turn_payload()), "session"))

    assert received == [2, None]


def test_hook_applies_the_requested_window_and_reverts_to_the_default_when_omitted() -> None:
    manager = YearWindowConversationManager()
    agent = Mock(conversation_manager=manager)

    def invoke(**state: object) -> int:
        main._apply_memory_window(Mock(agent=agent, invocation_state=state))
        return manager.keep_years

    assert invoke(memory_window_years=2) == 2
    assert invoke(memory_window_years=None) == 5


def test_a_busy_rejection_leaves_the_active_turns_window_alone() -> None:
    manager = YearWindowConversationManager(keep_years=5)
    agent = Agent(
        model=Mock(stateful=False),
        conversation_manager=manager,
        hooks=[main._apply_memory_window],
    )
    # A second invocation rejected by the busy guard must not reach BeforeInvocationEvent.
    assert agent._concurrency.try_acquire_lock()

    async def rejected() -> None:
        async for _ in agent.stream_async("hi", invocation_state={"memory_window_years": 1}):
            pass

    with pytest.raises(ConcurrencyException):
        asyncio.run(rejected())

    assert manager.keep_years == 5
