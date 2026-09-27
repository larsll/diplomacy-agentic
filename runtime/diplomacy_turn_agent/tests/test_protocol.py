import asyncio
import json
from unittest.mock import Mock

import main
import pytest
from protocol import SCHEMA_VERSION, parse_request, response_json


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


def test_send_messages_uses_the_canonical_message_schema(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "DIPLOMACY_TOOL_NAMES",
        "submit_orders,send_messages,end_negotiation,diary_entry,narrate",
    )

    tools = {tool.tool_spec["name"]: tool for tool in main._inline_tools()}

    assert {
        name: tool.tool_spec["inputSchema"]
        for name, tool in tools.items()
    } == {
        "submit_orders": main._tool_input_schema("actions.json", "submit_orders"),
        "send_messages": main._tool_input_schema("actions.json", "send_messages"),
        "end_negotiation": main._tool_input_schema("actions.json", "end_negotiation"),
        "diary_entry": main._tool_input_schema("actions.json", "diary_entry"),
        "narrate": main._tool_input_schema("narrator_actions.json", "narrate"),
    }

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


def test_tool_result_continues_the_existing_agent_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prior_tool_call = {
        "role": "assistant",
        "content": [
            {
                "toolUse": {
                    "toolUseId": "tool-1",
                    "name": "send_messages",
                    "input": {"messages": [{"to": "ENGLAND", "body": "Peace?"}]},
                }
            }
        ],
    }
    result_message = {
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

    class FakeAgent:
        def __init__(self) -> None:
            self.messages = [prior_tool_call]
            self.appended: list[dict[str, object]] = []

        async def _append_messages(self, message: dict[str, object]) -> None:
            self.appended.append(message)
            self.messages.append(message)

        async def stream_async(self, prompt: object):
            assert prompt is None
            self.messages.append(
                {
                    "role": "assistant",
                    "content": [
                        {
                            "toolUse": {
                                "toolUseId": "tool-2",
                                "name": "end_negotiation",
                                "input": {},
                            }
                        }
                    ],
                }
            )
            if False:
                yield None

    agent = FakeAgent()
    monkeypatch.setattr(main, "get_or_create_agent", lambda *_args: agent)
    request = parse_request(
        {
            "schemaVersion": SCHEMA_VERSION,
            "logicalTurnId": "turn-2",
            "messages": [prior_tool_call, result_message],
            "role": "FRANCE",
            "stage": "NEGOTIATION",
            "actorId": "actor-1",
        }
    )

    response = json.loads(asyncio.run(main._run_turn(request, "session-1")))

    assert agent.appended == [result_message]
    assert response["toolCalls"] == [
        {"id": "tool-2", "name": "end_negotiation", "input": {}}
    ]
