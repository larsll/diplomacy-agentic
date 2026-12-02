import io
import json
from typing import Any
from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError, ReadTimeoutError

from agents.adapter_types import (
    AgentBusyError,
    AgentMalformedOutputError,
    BedrockThrottlingError,
    ModelDeadlineError,
)
from agents.harness_bridge import (
    _MAX_DIARY_NARRATOR_RETRY_ATTEMPTS,
    _render_turn_context,
    builds_turn_handler,
    diary_turn_handler,
    narrator_turn_handler,
    negotiation_turn_handler,
    orders_turn_handler,
    retreats_turn_handler,
)
from agents.harness_bridge._common import _additional_instructions, _memory_window_years
from agents.harness_bridge.client import _invoke_once
from agents.harness_bridge.context import (
    _describe_order_outcomes,
    _render_game_state,
)
from agents.runtime_bridge.client import RuntimeInvocation, RuntimeModelInvocation


def _invoke_turn(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """One bare Harness invocation (no retries, validation or frames), surfacing its tool calls."""
    tool_calls = _invoke_once(
        harness_arn=event["harnessArn"],
        game_id=event["gameId"],
        power=event["power"],
        model_id=event.get("modelId"),
        provider=event.get("provider"),
        memory_window_years=_memory_window_years(event),
        additional_instructions=_additional_instructions(event),
        messages=[{"role": "user", "content": [{"text": _render_turn_context(event)}]}],
    )
    result: dict[str, Any] = {"toolCalls": tool_calls}
    for key, name in (
        ("submitOrders", "submit_orders"),
        ("diaryEntry", "diary_entry"),
        ("narration", "narrate"),
    ):
        if call := next((c for c in tool_calls if c["name"] == name), None):
            result[key] = call
    return result


@pytest.fixture(autouse=True)
def _clear_agentcore_client_cache() -> None:
    # _agentcore_client is lru_cache'd by timeout_s in production to reuse connections; tests
    # re-patch boto3.client every run, so a cached client from an earlier test would otherwise leak.
    from agents.harness_bridge import _agentcore_client

    _agentcore_client.cache_clear()


def test_harness_bridge_uses_private_actor_and_session_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": [
            {
                "contentBlockStart": {
                    "contentBlockIndex": 0,
                    "start": {"toolUse": {"toolUseId": "tool-1", "name": "send_message"}},
                }
            },
            {
                "contentBlockDelta": {
                    "contentBlockIndex": 0,
                    "delta": {"toolUse": {"input": '{"to":"ENGLAND","body":"Hello"}'}},
                }
            },
        ]
    }
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))

    response = _invoke_turn(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "round": 2,
            "inbox": [
                {"from": "ENGLAND", "to": "FRANCE", "body": "Shall we ally?"},
                {"from": "GERMANY", "to": "PUBLIC", "body": "Germany seeks peace."},
            ],
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
        },
        None,
    )

    assert response["toolCalls"] == [
        {"id": "tool-1", "name": "send_message", "input": {"to": "ENGLAND", "body": "Hello"}}
    ]
    assert "submitOrders" not in response
    assert (
        harness_client.invoke_harness.call_args.kwargs["actorId"]
        == "GAME-game-123-POWER-FRANCE-XXXXXXX"
    )
    assert (
        harness_client.invoke_harness.call_args.kwargs["runtimeSessionId"]
        == "GAME-game-123-FRANCE-XXXXXXXXXXXXX"
    )
    first_call = harness_client.invoke_harness.call_args_list[0]
    prompt = first_call.kwargs["messages"][0]["content"][0]["text"]
    assert "Any orders submitted earlier have not been executed" in prompt
    assert "ENGLAND -> FRANCE: Shall we ally?" in prompt
    assert "GERMANY -> PUBLIC: Germany seeks peace." in prompt
    assert "Call end_negotiation once you have nothing more to say" in prompt
    assert "model" not in harness_client.invoke_harness.call_args.kwargs


def test_harness_bridge_dispatches_runtime_arns_to_the_direct_runtime(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    invocation = RuntimeModelInvocation("call-1", "model-1", 100, 20, 30, 40, 1)
    runtime_call = Mock(
        return_value=RuntimeInvocation(
            tool_calls=[{"id": "tool-1", "name": "submit_orders", "input": {"orders": []}}],
            text_output="",
            model_invocations=[invocation],
        )
    )
    account_invocations = Mock(return_value=[])
    monkeypatch.setattr("agents.harness_bridge.client.invoke_runtime_once", runtime_call)
    monkeypatch.setattr("agents.runtime_bridge.usage.account_invocation_costs", account_invocations)

    response = _invoke_turn(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:runtime/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "phase": "orders",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
        },
        None,
    )

    assert response["submitOrders"]["name"] == "submit_orders"
    assert runtime_call.call_args.kwargs["runtime_arn"].endswith("runtime/france")
    account_invocations.assert_called_once_with("game-123", [invocation])


def test_harness_bridge_passes_thinking_config_when_model_id_given(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": [
            {
                "contentBlockStart": {
                    "contentBlockIndex": 0,
                    "start": {"toolUse": {"toolUseId": "tool-1", "name": "submit_orders"}},
                }
            },
            {
                "contentBlockDelta": {
                    "contentBlockIndex": 0,
                    "delta": {"toolUse": {"input": '{"orders":[]}'}},
                }
            },
        ]
    }
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))

    _invoke_turn(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "modelId": "global.anthropic.claude-sonnet-5",
            "phase": "orders",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
        },
        None,
    )

    assert harness_client.invoke_harness.call_args.kwargs["model"] == {
        "bedrockModelConfig": {
            "modelId": "global.anthropic.claude-sonnet-5",
            "maxTokens": 8192,
            "additionalParams": {
                "additionalModelRequestFields": {
                    "thinking": {"type": "adaptive"},
                    "output_config": {"effort": "medium"},
                },
            },
        }
    }


def test_harness_bridge_omits_additional_params_for_model_without_catalog_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": [
            {
                "contentBlockStart": {
                    "contentBlockIndex": 0,
                    "start": {"toolUse": {"toolUseId": "tool-1", "name": "submit_orders"}},
                }
            },
            {
                "contentBlockDelta": {
                    "contentBlockIndex": 0,
                    "delta": {"toolUse": {"input": '{"orders":[]}'}},
                }
            },
        ]
    }
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))

    _invoke_turn(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/germany",
            "gameId": "game-123",
            "power": "GERMANY",
            "modelId": "eu.amazon.nova-pro-v1:0",
            "phase": "orders",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
        },
        None,
    )

    assert harness_client.invoke_harness.call_args.kwargs["model"] == {
        "bedrockModelConfig": {"modelId": "eu.amazon.nova-pro-v1:0"}
    }


def test_harness_bridge_passes_flat_reasoning_for_responses_format_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": [
            {
                "contentBlockStart": {
                    "contentBlockIndex": 0,
                    "start": {"toolUse": {"toolUseId": "tool-1", "name": "submit_orders"}},
                }
            },
            {
                "contentBlockDelta": {
                    "contentBlockIndex": 0,
                    "delta": {"toolUse": {"input": '{"orders":[]}'}},
                }
            },
        ]
    }
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))

    _invoke_turn(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "modelId": "google.gemma-4-31b",
            "phase": "orders",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
        },
        None,
    )

    # responses-format models take a flat reasoning field (no additionalModelRequestFields
    # nesting) plus an explicit apiFormat, exactly as stored in the catalog entry.
    assert harness_client.invoke_harness.call_args.kwargs["model"] == {
        "bedrockModelConfig": {
            "modelId": "google.gemma-4-31b",
            "apiFormat": "responses",
            "additionalParams": {"reasoning": {"effort": "medium"}},
        }
    }


def test_harness_bridge_surfaces_submit_orders_call(monkeypatch: pytest.MonkeyPatch) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": [
            {
                "contentBlockStart": {
                    "contentBlockIndex": 0,
                    "start": {"toolUse": {"toolUseId": "tool-1", "name": "submit_orders"}},
                }
            },
            {
                "contentBlockDelta": {
                    "contentBlockIndex": 0,
                    "delta": {"toolUse": {"input": '{"orders":[]}'}},
                }
            },
        ]
    }
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))

    response = _invoke_turn(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "phase": "orders",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
        },
        None,
    )

    assert response["submitOrders"] == {
        "id": "tool-1",
        "name": "submit_orders",
        "input": {"orders": []},
    }
    first_call = harness_client.invoke_harness.call_args_list[0]
    prompt = first_call.kwargs["messages"][0]["content"][0]["text"]
    assert "You must call submit_orders now with one order for every unit you control" in prompt


def test_harness_bridge_treats_no_argument_tool_call_as_empty_object(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": [
            {
                "contentBlockStart": {
                    "contentBlockIndex": 0,
                    "start": {"toolUse": {"toolUseId": "tool-1", "name": "end_negotiation"}},
                }
            },
        ]
    }
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))

    response = _invoke_turn(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "round": 1,
            "inbox": [],
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
        },
        None,
    )

    assert response["toolCalls"] == [{"id": "tool-1", "name": "end_negotiation", "input": {}}]


_OUTCOMES = [
    {
        "power": "FRANCE",
        "type": "MOVE",
        "location": "Paris",
        "destination": "Burgundy",
        "result": "succeeded",
        "attributedTo": "AGENT",
        "classification": "OFFENSIVE",
    }
]
_RESOLVED_STATE = {
    "map": "standard",
    "phase": "1901-FALL-MOVEMENT",
    "units": [{"power": "FRANCE", "type": "ARMY", "location": "Burgundy"}],
    "orderOutcomes": _OUTCOMES,
}


def test_orders_context_does_not_resend_state_or_outcomes() -> None:
    prompt = _render_turn_context({"phase": "orders", "inbox": [], "gameState": _RESOLVED_STATE})

    assert prompt.startswith("1901-FALL-MOVEMENT Orders. ")
    assert "game state" not in prompt
    assert "Burgundy" not in prompt
    assert "Results of the previous phase" not in prompt


@pytest.mark.parametrize("phase", ["negotiate", "diary", "retreats", "builds"])
def test_outcomes_are_rendered_once_as_text_not_inside_the_state_json(phase: str) -> None:
    prompt = _render_turn_context({"phase": phase, "round": 1, "gameState": _RESOLVED_STATE})

    assert "FRANCE: Paris MOVE -> Burgundy (succeeded)" in prompt
    assert prompt.count("Paris") == 1
    assert "orderOutcomes" not in prompt
    assert "Units:\n  FRANCE: ARMY at Burgundy" in prompt
    assert prompt.index("Results of the previous phase") < prompt.index("Units:")


def test_outcomes_name_the_supported_unit_and_every_power_s_orders() -> None:
    outcomes = [
        {
            "power": "GERMANY",
            "type": "SUPPORT",
            "unitType": "ARMY",
            "location": "Tyrolia",
            "source": "Bohemia",
            "destination": "Vienna",
            "result": "support cut",
        },
        {
            "power": "GERMANY",
            "type": "SUPPORT",
            "unitType": "ARMY",
            "location": "Munich",
            "source": "Kiel",
            "destination": "Kiel",
            "result": "support given",
        },
        {
            "power": "ENGLAND",
            "type": "CONVOY_TRANSPORT",
            "unitType": "FLEET",
            "location": "North Sea",
            "source": "Yorkshire",
            "destination": "Norway",
            "result": "convoy succeeded",
        },
        {
            "power": "AUSTRIA",
            "type": "HOLD",
            "unitType": "ARMY",
            "location": "Vienna",
            "attributedTo": "SYSTEM_DEFAULT",
            "result": "held",
        },
    ]

    text = _describe_order_outcomes(outcomes)

    assert "GERMANY: ARMY at Tyrolia SUPPORT Bohemia -> Vienna (support cut)" in text
    assert "GERMANY: ARMY at Munich SUPPORT Kiel holding (support given)" in text
    assert "ENGLAND: FLEET at North Sea CONVOY Yorkshire -> Norway (convoy succeeded)" in text
    assert (
        "AUSTRIA: ARMY at Vienna HOLD (held; default applied, no valid order was received)" in text
    )


def test_board_is_rendered_as_text_not_json() -> None:
    state = {
        "map": "standard",
        "phase": "1901-WINTER-ADJUSTMENT",
        "units": [
            {"power": "ENGLAND", "type": "FLEET", "location": "Belgium Coast"},
            {"power": "ENGLAND", "type": "ARMY", "location": "London"},
        ],
        "supplyCenters": {"ENGLAND": ["Belgium", "London"], "FRANCE": []},
        "dislodged": [
            {
                "power": "FRANCE",
                "type": "ARMY",
                "location": "Paris",
                "retreatOptions": ["Gascony", "Picardy"],
            }
        ],
        "adjustmentCounts": {"ENGLAND": 2, "FRANCE": -1},
        "orderOutcomes": _OUTCOMES,
    }

    board = _render_game_state(state)

    assert board == (
        "Units:\n"
        "  ENGLAND: FLEET at Belgium Coast, ARMY at London\n"
        "Supply centers:\n"
        "  ENGLAND (2): Belgium, London\n"
        "Dislodged units (must retreat or disband):\n"
        "  FRANCE: ARMY at Paris, retreat options: Gascony, Picardy"
    )
    assert "Pending adjustments" not in board


def test_negotiation_round_one_separates_the_recap_from_the_inbox() -> None:
    event = {"phase": "negotiate", "round": 1, "gameState": _RESOLVED_STATE, "narration": "Recap."}

    for diary_recorded in (True, False):
        text = _render_turn_context({**event, "diaryRecorded": diary_recorded})
        assert "(none)\n\nThe announcer's recap" in text


def test_builds_prompt_skips_results_and_board_the_diary_already_showed() -> None:
    event = {
        "phase": "builds",
        "gameState": _RESOLVED_STATE,
        "requiredCount": 1,
        "diaryRecorded": True,
    }

    shown = _render_turn_context(event)
    resent = _render_turn_context({**event, "diaryRecorded": False})
    retried = _render_turn_context({**event, "retryReason": "Illegal build."})

    assert "unchanged since the resolved game state in your latest diary prompt" in shown
    assert "Burgundy" not in shown
    assert "FRANCE: ARMY at Burgundy" in resent
    assert "FRANCE: ARMY at Burgundy" in retried


def test_negotiation_round_one_skips_the_board_the_diary_already_showed() -> None:
    event = {"phase": "negotiate", "round": 1, "gameState": _RESOLVED_STATE, "narration": "Recap."}

    shown = _render_turn_context({**event, "diaryRecorded": True})
    resent = _render_turn_context({**event, "diaryRecorded": False})

    assert "Recap." in shown
    assert "unchanged since the resolved game state in your latest diary prompt" in shown
    assert "Burgundy" not in shown
    assert "Paris MOVE -> Burgundy" in resent
    assert "FRANCE: ARMY at Burgundy" in resent


def test_negotiation_turn_handler_tells_round_one_whether_the_diary_was_recorded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.side_effect = [
        {"stream": _tool_use_stream("tool-1", "send_messages", '{"messages":[]}')},
        {"stream": _tool_use_stream("tool-2", "end_negotiation", "{}")},
        {"stream": _tool_use_stream("tool-3", "end_negotiation", "{}")},
    ]
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    monkeypatch.setattr("agents.harness_bridge.negotiation.load_inbox", Mock(return_value=[]))
    monkeypatch.setattr("agents.harness_bridge.negotiation.diary_recorded", Mock(return_value=True))
    monkeypatch.setattr("agents.harness_bridge.negotiation.write_frames", Mock())
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", Mock())

    negotiation_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/germany",
            "gameId": "game-123",
            "power": "GERMANY",
            "round": 1,
            "gameState": _RESOLVED_STATE,
            "config": {"timing": {"maxMessagesPerAgentPerRound": 3, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    first_call = harness_client.invoke_harness.call_args_list[0]
    prompt = first_call.kwargs["messages"][0]["content"][0]["text"]
    assert "Burgundy" not in prompt
    assert "latest diary prompt" in prompt


def test_retreats_context_prompts_for_retreat_or_disband() -> None:
    prompt = _render_turn_context(
        {
            "phase": "retreats",
            "gameState": {"map": "standard", "phase": "1901-SPRING-RETREAT"},
        }
    )

    assert "RETREAT" in prompt and "DISBAND" in prompt


def test_builds_context_prompts_for_build_or_disband() -> None:
    prompt = _render_turn_context(
        {
            "phase": "builds",
            "gameState": {"map": "standard", "phase": "1901-WINTER-ADJUSTMENT"},
        }
    )

    assert "BUILD" in prompt and "DISBAND" in prompt


def test_context_reports_unused_builds_from_the_previous_winter() -> None:
    prompt = _render_turn_context(
        {
            "phase": "diary",
            "gameState": {
                "map": "standard",
                "phase": "1905-SPRING-MOVEMENT",
                "orderOutcomes": [
                    {
                        "type": "WAIVE",
                        "power": "RUSSIA",
                        "count": 1,
                        "result": "blocked, no unoccupied home supply center",
                    }
                ],
            },
        }
    )

    assert "RUSSIA: 1 unused build(s) (blocked, no unoccupied home supply center)" in prompt


def test_builds_context_states_the_required_build_count() -> None:
    prompt = _render_turn_context(
        {
            "phase": "builds",
            "requiredCount": 2,
            "gameState": {"map": "standard", "phase": "1901-WINTER-ADJUSTMENT"},
        }
    )

    assert "BUILD up to 2" in prompt


def test_builds_context_lists_available_build_locations() -> None:
    prompt = _render_turn_context(
        {
            "phase": "builds",
            "requiredCount": 1,
            "availableBuildLocations": [
                {"territory": "Paris", "army": "Paris"},
                {"territory": "Kiel", "army": "Kiel", "fleet": ["Kiel Coast"]},
                {
                    "territory": "St. Petersburg",
                    "army": "St. Petersburg",
                    "fleet": ["St. Petersburg North Coast", "St. Petersburg South Coast"],
                },
            ],
            "gameState": {"map": "standard", "phase": "1901-WINTER-ADJUSTMENT"},
        }
    )

    assert "Paris (ARMY only, location='Paris')" in prompt
    assert "Kiel (ARMY at location='Kiel' or FLEET at location='Kiel Coast')" in prompt
    assert (
        "St. Petersburg (ARMY at location='St. Petersburg' or FLEET at one of: "
        "'St. Petersburg North Coast', 'St. Petersburg South Coast')" in prompt
    )


def test_builds_context_states_when_all_home_centers_are_occupied() -> None:
    prompt = _render_turn_context(
        {
            "phase": "builds",
            "requiredCount": 1,
            "availableBuildLocations": [],
            "gameState": {"map": "standard", "phase": "1901-WINTER-ADJUSTMENT"},
        }
    )

    assert "All of your home supply centers are currently occupied" in prompt


def test_builds_context_states_the_required_disband_count() -> None:
    prompt = _render_turn_context(
        {
            "phase": "builds",
            "requiredCount": -1,
            "gameState": {"map": "standard", "phase": "1901-WINTER-ADJUSTMENT"},
        }
    )

    assert "must DISBAND 1" in prompt


@pytest.mark.parametrize("required_count", [0, None])
def test_builds_context_without_a_build_or_disband_quota_is_generic(
    required_count: int | None,
) -> None:
    prompt = _render_turn_context(
        {
            "phase": "builds",
            "requiredCount": required_count,
            "gameState": {"map": "standard", "phase": "1901-WINTER-ADJUSTMENT"},
        }
    )

    assert "BUILD (with 'unitType' and 'location') or DISBAND orders" in prompt
    assert "BUILD up to" not in prompt
    assert "must DISBAND" not in prompt


def test_builds_context_retry_prompt_states_the_rejection_reason() -> None:
    prompt = _render_turn_context(
        {
            "phase": "builds",
            "retryReason": "Too many builds submitted for GERMANY",
            "gameState": {"map": "standard", "phase": "1901-WINTER-ADJUSTMENT"},
        }
    )

    assert "rejected: Too many builds submitted for GERMANY" in prompt


def test_builds_context_confirm_forfeiture_prompt_asks_directly_without_rejection_wording() -> None:
    prompt = _render_turn_context(
        {
            "phase": "builds",
            "requiredCount": 1,
            "retryReason": "Are you sure you want to forfeit your build(s)?",
            "retryErrorType": "ConfirmBuildForfeiture",
            "gameState": {"map": "standard", "phase": "1901-WINTER-ADJUSTMENT"},
        }
    )

    assert "Are you sure you want to forfeit your build(s)?" in prompt
    assert "rejected" not in prompt


def test_harness_bridge_surfaces_diary_entry_call(monkeypatch: pytest.MonkeyPatch) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": [
            {
                "contentBlockStart": {
                    "contentBlockIndex": 0,
                    "start": {"toolUse": {"toolUseId": "tool-1", "name": "diary_entry"}},
                }
            },
            {
                "contentBlockDelta": {
                    "contentBlockIndex": 0,
                    "delta": {
                        "toolUse": {
                            "input": '{"summary":"Held the line.","plan":"Ally with GERMANY."}'
                        }
                    },
                }
            },
        ]
    }
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))

    response = _invoke_turn(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "phase": "diary",
            "gameState": {"map": "standard", "phase": "1901-FALL-MOVEMENT"},
        },
        None,
    )

    assert response["diaryEntry"] == {
        "id": "tool-1",
        "name": "diary_entry",
        "input": {"summary": "Held the line.", "plan": "Ally with GERMANY."},
    }
    first_call = harness_client.invoke_harness.call_args_list[0]
    prompt = first_call.kwargs["messages"][0]["content"][0]["text"]
    assert "call diary_entry to privately record" in prompt
    assert "never seen by other powers" in prompt


def _adjustment_diary_prompt(power: str, game_state: dict[str, Any]) -> str:
    return _render_turn_context(
        {
            "phase": "diary",
            "power": power,
            "gameState": {"map": "standard", "phase": "1905-SPRING-MOVEMENT", **game_state},
        }
    )


@pytest.mark.parametrize(
    ("next_phase", "resolved", "upcoming"),
    [
        (
            "1902-FALL-MOVEMENT",
            "Spring movement (and any retreats) has resolved",
            "Fall negotiation",
        ),
        (
            "1902-WINTER-ADJUSTMENT",
            "Fall movement (and any retreats) has resolved",
            "Winter adjustment",
        ),
        ("1903-SPRING-MOVEMENT", "The Winter adjustment has resolved", "Spring negotiation"),
    ],
)
def test_diary_prompt_names_the_phase_that_just_resolved(
    next_phase: str, resolved: str, upcoming: str
) -> None:
    prompt = _render_turn_context(
        {
            "phase": "diary",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": next_phase},
        }
    )

    assert resolved in prompt
    assert upcoming in prompt
    assert "movement phase has resolved" not in prompt
    # No adjustmentCounts in this state, so no personal adjustment note is rendered.
    assert "Your Winter adjustment" not in prompt


def test_adjustment_diary_prompt_reports_blocked_builds_to_the_owed_power() -> None:
    prompt = _adjustment_diary_prompt(
        "RUSSIA",
        {
            "adjustmentCounts": {"RUSSIA": 1, "FRANCE": 0},
            "orderOutcomes": [
                {
                    "type": "WAIVE",
                    "power": "RUSSIA",
                    "count": 1,
                    "attributedTo": "SYSTEM_DEFAULT",
                    "result": "blocked, no unoccupied home supply center",
                }
            ],
        },
    )

    assert "The Winter adjustment has resolved" in prompt
    assert "Before Spring negotiation begins" in prompt
    assert "movement phase" not in prompt
    assert "you were owed 1 build(s) and built 0" in prompt
    assert "1 build(s) could not be used" in prompt
    assert "Vacate a home center" in prompt
    assert "Builds are never banked" in prompt


def test_adjustment_diary_prompt_reports_a_chosen_waiver() -> None:
    prompt = _adjustment_diary_prompt(
        "AUSTRIA",
        {
            "adjustmentCounts": {"AUSTRIA": 2},
            "orderOutcomes": [
                {
                    "type": "BUILD",
                    "power": "AUSTRIA",
                    "unitType": "ARMY",
                    "location": "Vienna",
                    "result": "succeeded",
                },
                {
                    "type": "WAIVE",
                    "power": "AUSTRIA",
                    "count": 1,
                    "attributedTo": "AGENT",
                    "result": "waived",
                },
            ],
        },
    )

    assert "owed 2 build(s) and built 1" in prompt
    assert "1 build(s) went unused" in prompt
    assert "could not be used" not in prompt


def test_adjustment_diary_prompt_reports_no_adjustment_needed() -> None:
    prompt = _adjustment_diary_prompt(
        "FRANCE",
        {
            "adjustmentCounts": {"FRANCE": 0, "RUSSIA": 1},
            "units": [
                {"power": "FRANCE", "type": "ARMY", "location": "Paris"},
                {"power": "RUSSIA", "type": "ARMY", "location": "Moscow"},
            ],
            "supplyCenters": {"FRANCE": ["Paris"], "RUSSIA": ["Moscow"]},
        },
    )

    assert "none needed - your 1 unit(s) matched your 1 supply center(s)" in prompt
    assert "owed" not in prompt


def test_adjustment_diary_prompt_reports_forced_disbands() -> None:
    prompt = _adjustment_diary_prompt(
        "ITALY",
        {
            "adjustmentCounts": {"ITALY": -1},
            "orderOutcomes": [
                {"type": "DISBAND", "power": "ITALY", "location": "Rome", "result": "disbanded"}
            ],
        },
    )

    assert "had to disband 1; 1 disband order(s) were applied" in prompt


def test_adjustment_diary_prompt_reports_units_the_system_disbanded() -> None:
    prompt = _adjustment_diary_prompt(
        "ITALY",
        {
            "adjustmentCounts": {"ITALY": -2},
            "orderOutcomes": [
                {"type": "DISBAND", "power": "ITALY", "location": "Rome", "result": "disbanded"},
                {
                    "type": "DISBAND",
                    "power": "ITALY",
                    "location": "Naples",
                    "result": "disbanded",
                    "attributedTo": "SYSTEM_DEFAULT",
                },
            ],
        },
    )

    assert "had to disband 2; 1 disband order(s) were applied" in prompt
    assert "1 more were disbanded for you in alphabetical order: Naples" in prompt


def test_harness_bridge_surfaces_narrate_call(monkeypatch: pytest.MonkeyPatch) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": [
            {
                "contentBlockStart": {
                    "contentBlockIndex": 0,
                    "start": {"toolUse": {"toolUseId": "tool-1", "name": "narrate"}},
                }
            },
            {
                "contentBlockDelta": {
                    "contentBlockIndex": 0,
                    "delta": {
                        "toolUse": {
                            "input": (
                                '{"overview":"France advances.",'
                                '"countries":[{"power":"FRANCE","note":"Bold."}],'
                                '"opportunities":["Watch the Channel"],'
                                '"summary":"France and Germany remain at peace."}'
                            )
                        }
                    },
                }
            },
        ]
    }
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))

    response = _invoke_turn(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/narrator",
            "gameId": "game-123",
            "power": "NARRATOR",
            "phase": "narrate",
            "previousSummary": "The game has just begun.",
            "gameState": {"map": "standard", "phase": "1901-FALL-MOVEMENT"},
        },
        None,
    )

    assert response["narration"] == {
        "id": "tool-1",
        "name": "narrate",
        "input": {
            "overview": "France advances.",
            "countries": [{"power": "FRANCE", "note": "Bold."}],
            "opportunities": ["Watch the Channel"],
            "summary": "France and Germany remain at peace.",
        },
    }
    first_call = harness_client.invoke_harness.call_args_list[0]
    prompt = first_call.kwargs["messages"][0]["content"][0]["text"]
    assert "The game has just begun." in prompt
    assert "Call narrate" in prompt


def test_narrate_context_welcome_when_no_previous_summary() -> None:
    prompt = _render_turn_context(
        {
            "phase": "narrate",
            "resolution": [],
            "isWelcome": True,
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
        }
    )

    assert "short welcome" in prompt
    assert "(the game has just begun)" in prompt


def test_narrate_context_recaps_previous_season() -> None:
    prompt = _render_turn_context(
        {
            "phase": "narrate",
            "isWelcome": False,
            "previousSummary": "The powers have been at peace.",
            "gameState": {"map": "standard", "phase": "1901-FALL-MOVEMENT"},
        }
    )

    assert "The season that just ended is Spring 1901." in prompt
    assert "The powers have been at peace." in prompt


def test_narrate_context_after_winter_recaps_fall_and_the_adjustment() -> None:
    prompt = _render_turn_context(
        {
            "phase": "narrate",
            "isWelcome": False,
            "previousSummary": "The powers have been at peace.",
            "gameState": {"map": "standard", "phase": "1902-SPRING-MOVEMENT"},
        }
    )

    assert "Fall 1901 (and the Winter 1901 adjustment that followed it)" in prompt
    assert "credit captures to Fall" in prompt
    assert "credit captures to Fall" not in _render_turn_context(
        {
            "phase": "narrate",
            "isWelcome": False,
            "previousSummary": "The powers have been at peace.",
            "gameState": {"map": "standard", "phase": "1901-FALL-MOVEMENT"},
        }
    )


def test_diary_and_narrator_show_the_earlier_movement_outcomes_after_retreats() -> None:
    state = {
        "phase": "1901-FALL-MOVEMENT",
        "earlierOrderOutcomes": [
            {"power": "GERMANY", "type": "MOVE", "location": "Munich", "destination": "Ruhr"}
        ],
        "orderOutcomes": [{"power": "FRANCE", "type": "DISBAND", "location": "Paris"}],
    }

    for phase in ("diary", "narrate"):
        prompt = _render_turn_context({"phase": phase, "gameState": state})

        assert prompt.index("GERMANY: Munich MOVE -> Ruhr") < prompt.index("FRANCE: Paris DISBAND")


def test_diary_after_winter_omits_the_earlier_fall_outcomes() -> None:
    prompt = _render_turn_context(
        {
            "phase": "diary",
            "gameState": {
                "phase": "1902-SPRING-MOVEMENT",
                "earlierOrderOutcomes": [
                    {"power": "GERMANY", "type": "MOVE", "location": "Munich"}
                ],
                "orderOutcomes": [{"power": "FRANCE", "type": "BUILD", "location": "Paris"}],
            },
        }
    )

    assert "FRANCE: Paris BUILD" in prompt
    assert "GERMANY" not in prompt


def test_narrate_context_includes_order_results_before_the_board_as_text() -> None:
    prompt = _render_turn_context(
        {"phase": "narrate", "previousSummary": "Peace.", "gameState": _RESOLVED_STATE}
    )

    assert "FRANCE: Paris MOVE -> Burgundy (succeeded)" in prompt
    assert prompt.index("Results of the previous phase") < prompt.index("Units:")
    assert "orderOutcomes" not in prompt
    assert "attributedTo" not in prompt


def test_narration_is_injected_into_first_negotiation_round() -> None:
    event = {
        "phase": "negotiate",
        "round": 1,
        "inbox": [],
        "gameState": {"phase": "1901-FALL-MOVEMENT", "orderOutcomes": None},
        "narration": "Overview: Fleets clash in the Channel.",
    }
    prompt = _render_turn_context(event)

    assert "The announcer's recap of the season that just ended" in prompt
    assert "Fleets clash in the Channel." in prompt

    # Round 2 must not re-inject the narration.
    prompt2 = _render_turn_context({**event, "round": 2})
    assert "The announcer's recap of the season that just ended" not in prompt2


def test_negotiation_context_surfaces_per_round_message_cap() -> None:
    prompt = _render_turn_context(
        {
            "phase": "negotiate",
            "round": 1,
            "inbox": [],
            "gameState": {"phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"maxMessagesPerAgentPerRound": 2}},
        }
    )

    assert "Hard limit: you may send at most 2 message(s) in total this round" in prompt
    assert "counted across all of your send_messages calls combined" in prompt


def test_negotiation_context_omits_cap_when_unset() -> None:
    prompt = _render_turn_context(
        {
            "phase": "negotiate",
            "round": 1,
            "inbox": [],
            "gameState": {"phase": "1901-SPRING-MOVEMENT"},
        }
    )

    assert "Hard limit" not in prompt


def test_harness_bridge_translates_throttling(monkeypatch: pytest.MonkeyPatch) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.side_effect = ClientError(
        {"Error": {"Code": "ThrottlingException", "Message": "slow down"}},
        "InvokeHarness",
    )
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))

    with pytest.raises(BedrockThrottlingError):
        _invoke_turn(
            {
                "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
                "gameId": "game-123",
                "power": "FRANCE",
                "gameState": {"phase": "1901-SPRING-MOVEMENT"},
            },
            None,
        )


def test_harness_bridge_rejects_missing_tool_use(monkeypatch: pytest.MonkeyPatch) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {"stream": []}
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))

    with pytest.raises(AgentMalformedOutputError):
        _invoke_turn(
            {
                "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
                "gameId": "game-123",
                "power": "FRANCE",
                "gameState": {"phase": "1901-SPRING-MOVEMENT"},
            },
            None,
        )


def _tool_use_stream(tool_use_id: str, name: str, input_json: str) -> list[dict[str, Any]]:
    return [
        {
            "contentBlockStart": {
                "contentBlockIndex": 0,
                "start": {"toolUse": {"toolUseId": tool_use_id, "name": name}},
            }
        },
        {
            "contentBlockDelta": {
                "contentBlockIndex": 0,
                "delta": {"toolUse": {"input": input_json}},
            }
        },
    ]


def test_negotiation_turn_handler_replays_last_toolUse_turn_on_correction_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.side_effect = [
        {
            "stream": _tool_use_stream(
                "tool-1",
                "send_messages",
                '{"messages":[{"to":"GERMANY","body":"hi"}]}',
            )
        },
        {"stream": _tool_use_stream("tool-2", "end_negotiation", "{}")},
        {"stream": _tool_use_stream("tool-3", "end_negotiation", "{}")},
    ]
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    monkeypatch.setattr("agents.harness_bridge.negotiation.load_inbox", Mock(return_value=[]))
    monkeypatch.setattr("agents.harness_bridge.negotiation.write_frames", Mock())
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", Mock())

    result = negotiation_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/germany",
            "gameId": "game-123",
            "power": "GERMANY",
            "round": 1,
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"maxMessagesPerAgentPerRound": 3, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"written": 0, "ready": True}
    assert harness_client.invoke_harness.call_count == 3
    retry_messages = harness_client.invoke_harness.call_args_list[1].kwargs["messages"]
    # The Harness session doesn't reliably have the assistant's toolUse turn recorded yet by
    # the immediately-following retry, so it must be replayed - but no earlier history/context.
    assert len(retry_messages) == 2
    assert retry_messages[0] == {
        "role": "assistant",
        "content": [
            {
                "toolUse": {
                    "toolUseId": "tool-1",
                    "name": "send_messages",
                    "input": {"messages": [{"to": "GERMANY", "body": "hi"}]},
                }
            }
        ],
    }
    assert retry_messages[1]["role"] == "user"
    tool_result = retry_messages[1]["content"][0]["toolResult"]
    assert tool_result["toolUseId"] == "tool-1"
    assert tool_result["status"] == "error"


def test_negotiation_turn_handler_treats_submit_orders_as_readiness_with_error_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.side_effect = [
        {"stream": _tool_use_stream("tool-1", "submit_orders", '{"orders":[]}')},
        {"stream": _tool_use_stream("tool-2", "end_negotiation", "{}")},
    ]
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    monkeypatch.setattr("agents.harness_bridge.negotiation.load_inbox", Mock(return_value=[]))
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.negotiation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = negotiation_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/germany",
            "gameId": "game-123",
            "power": "GERMANY",
            "round": 1,
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"maxMessagesPerAgentPerRound": 3, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    # submit_orders during negotiation still counts as readiness (not discarded/retried)...
    assert result == {"written": 0, "ready": True}
    frames = write_frames_mock.call_args.args[1]
    assert frames[0]["type"] == "NEGOTIATION_READY"
    assert frames[0]["payload"] == {"power": "GERMANY", "via": "submit_orders", "round": 1}
    # ...but the model is told this specific call was invalid, via the confirmation toolResult.
    confirmation_messages = harness_client.invoke_harness.call_args_list[1].kwargs["messages"]
    tool_result = confirmation_messages[1]["content"][0]["toolResult"]
    assert tool_result["toolUseId"] == "tool-1"
    assert tool_result["status"] == "error"
    assert "submit_orders is invalid during negotiation" in tool_result["content"][0]["text"]


def test_negotiation_turn_with_only_diary_entry_writes_pass_frame_with_usage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime_call = Mock(
        side_effect=[
            RuntimeInvocation(
                tool_calls=[{"id": "tool-1", "name": "diary_entry", "input": {}}],
                text_output="",
                model_invocations=[RuntimeModelInvocation("call-1", "model-1", 100, 20, 30, 40, 1)],
            ),
            RuntimeInvocation(tool_calls=[], text_output="", model_invocations=[]),
        ]
    )
    monkeypatch.setattr("agents.harness_bridge.client.invoke_runtime_once", runtime_call)
    monkeypatch.setattr("agents.harness_bridge.negotiation.load_inbox", Mock(return_value=[]))
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.negotiation.write_frames", write_frames_mock)

    result = negotiation_turn_handler(
        {
            "runtimeArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:runtime/russia",
            "harnessArn": "unused",
            "gameId": "game-123",
            "power": "RUSSIA",
            "round": 2,
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"maxMessagesPerAgentPerRound": 3, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"written": 0, "ready": False}
    frames = write_frames_mock.call_args.args[1]
    assert [frame["type"] for frame in frames] == ["NEGOTIATION_PASS"]
    payload = frames[0]["payload"]
    assert payload["power"] == "RUSSIA"
    assert payload["round"] == 2
    assert payload["tools"] == ["diary_entry"]
    assert payload["tokenUsage"]["modelCallCount"] == 1
    assert payload["tokenUsage"]["modelId"] == "model-1"


def test_orders_turn_handler_writes_order_submitted_frame_on_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": _tool_use_stream(
            "tool-1", "submit_orders", '{"orders":[{"type":"HOLD","location":"PAR"}]}'
        )
    }
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    monkeypatch.setattr("agents.harness_bridge.orders._validate_orders", Mock(return_value=None))
    load_messages = Mock(return_value=[{"from": "ENGLAND", "to": "FRANCE", "body": "Support me."}])
    monkeypatch.setattr("agents.harness_bridge.orders.load_messages_for_round", load_messages)
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.orders.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = orders_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "negotiationRound": 3,
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"orderRetryLimit": 2, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"power": "FRANCE", "orders": [{"type": "HOLD", "location": "PAR"}]}
    load_messages.assert_called_once_with("game-123", "FRANCE", "1901-SPRING-MOVEMENT", 3)
    prompt = harness_client.invoke_harness.call_args_list[0].kwargs["messages"][0]["content"][0][
        "text"
    ]
    assert "Messages from the final negotiation round" in prompt
    assert "ENGLAND -> FRANCE: Support me." in prompt
    frames = write_frames_mock.call_args.args[1]
    assert frames[0]["type"] == "ORDER_SUBMITTED"


def test_orders_frame_aggregates_runtime_retry_token_usage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime_call = Mock(
        side_effect=[
            RuntimeInvocation(
                tool_calls=[{"id": "tool-1", "name": "end_negotiation", "input": {}}],
                text_output="",
                model_invocations=[RuntimeModelInvocation("call-1", "model-1", 100, 20, 30, 40, 1)],
            ),
            RuntimeInvocation(
                tool_calls=[
                    {
                        "id": "tool-2",
                        "name": "submit_orders",
                        "input": {"orders": [{"type": "HOLD", "location": "PAR"}]},
                    }
                ],
                text_output="",
                model_invocations=[RuntimeModelInvocation("call-2", "model-1", 50, 10, 15, 5, 1)],
            ),
            RuntimeInvocation(
                tool_calls=[],
                text_output="",
                model_invocations=[],
            ),
        ]
    )
    monkeypatch.setattr("agents.harness_bridge.client.invoke_runtime_once", runtime_call)
    monkeypatch.setattr("agents.harness_bridge.orders._validate_orders", Mock(return_value=None))
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.orders.write_frames", write_frames_mock)

    orders_turn_handler(
        {
            "runtimeArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:runtime/france",
            "harnessArn": "unused",
            "gameId": "game-123",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"orderRetryLimit": 2, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    payload = write_frames_mock.call_args.args[1][0]["payload"]
    assert payload["tokenUsage"] == {
        "modelCallCount": 2,
        "inputTokens": 150,
        "outputTokens": 30,
        "cacheReadInputTokens": 45,
        "cacheWriteInputTokens": 45,
        "modelId": "model-1",
    }


def test_runtime_model_unavailable_accounts_usage_retries_in_process_and_then_raises(
    monkeypatch: pytest.MonkeyPatch, throttling_sleep: Mock
) -> None:
    partial_usage = RuntimeModelInvocation("partial", "model-1", 900, 12, 0, 0, 3000)
    runtime_call = Mock(
        return_value=RuntimeInvocation([], "", [partial_usage], stop_reason="model_unavailable")
    )
    account = Mock(return_value=[])
    frames = Mock()
    monkeypatch.setattr("agents.harness_bridge.client.invoke_runtime_once", runtime_call)
    monkeypatch.setattr("agents.runtime_bridge.usage.account_invocation_costs", account)
    monkeypatch.setattr("agents.harness_bridge.diary.write_frames", frames)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", frames)

    with pytest.raises(BedrockThrottlingError):
        diary_turn_handler(
            {
                "runtimeArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:runtime/austria",
                "harnessArn": "unused",
                "gameId": "game-123",
                "power": "AUSTRIA",
                "gameState": {"map": "standard", "phase": "1901-FALL-MOVEMENT"},
                "config": {"timing": {"modelCallTimeoutSeconds": 90}},
            },
            None,
        )

    # One initial call plus four in-process retries, each accounted; then Step Functions' Catch.
    assert runtime_call.call_count == 5
    assert [call.args[0] for call in throttling_sleep.call_args_list] == [2.0, 4.0, 8.0, 16.0]
    assert account.call_count == 5
    account.assert_called_with("game-123", [partial_usage])
    frames.assert_not_called()


@pytest.mark.parametrize("recover", [True, False])
def test_diary_runtime_truncation_accounts_usage_and_retries(
    monkeypatch: pytest.MonkeyPatch,
    recover: bool,
) -> None:
    truncated_usage = RuntimeModelInvocation("truncated", "model-1", 21430, 4096, 0, 0, 47822)
    success_usage = RuntimeModelInvocation("success", "model-1", 25000, 100, 0, 0, 1000)
    truncated = RuntimeInvocation([], "", [truncated_usage], stop_reason="max_tokens")
    success = RuntimeInvocation(
        [
            {
                "id": "diary",
                "name": "diary_entry",
                "input": {
                    "summary": "Italy entered Trieste. Russia entered Galicia.",
                    "plan": "Defend the home centers.",
                },
            }
        ],
        "",
        [success_usage],
    )
    runtime_call = Mock(
        side_effect=(
            [truncated, success]
            if recover
            else [truncated] * (_MAX_DIARY_NARRATOR_RETRY_ATTEMPTS + 1)
        )
    )
    account = Mock(return_value=[])
    frames = Mock()
    monkeypatch.setattr("agents.harness_bridge.client.invoke_runtime_once", runtime_call)
    monkeypatch.setattr("agents.runtime_bridge.usage.account_invocation_costs", account)
    monkeypatch.setattr("agents.harness_bridge.diary._send_confirmation", Mock())
    monkeypatch.setattr("agents.harness_bridge.diary.write_frames", frames)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", frames)

    diary_turn_handler(
        {
            "runtimeArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:runtime/austria",
            "harnessArn": "unused",
            "gameId": "game-123",
            "power": "AUSTRIA",
            "gameState": {"map": "standard", "phase": "1901-FALL-MOVEMENT"},
            "config": {"timing": {"modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    frame = frames.call_args.args[1][0]
    assert frame["type"] == ("DIARY_ENTRY" if recover else "DEGRADED_EVENT")
    expected_calls = 2 if recover else _MAX_DIARY_NARRATOR_RETRY_ATTEMPTS + 1
    assert runtime_call.call_count == expected_calls
    assert account.call_count == expected_calls
    account.assert_any_call("game-123", [truncated_usage])
    assert frame["payload"]["tokenUsage"]["modelCallCount"] == expected_calls
    assert frame["payload"]["tokenUsage"]["outputTokens"] == (
        4196 if recover else 4096 * expected_calls
    )
    correction = runtime_call.call_args_list[1].kwargs["messages"][0]["content"][0]["text"]
    assert "exhausted its output token limit" in correction
    if not recover:
        assert frame["payload"]["reason"] == "MALFORMED_OUTPUT"


def test_runtime_order_confirmation_is_persistence_only(monkeypatch: pytest.MonkeyPatch) -> None:
    runtime_call = Mock(
        side_effect=[
            RuntimeInvocation(
                [{"id": "order", "name": "submit_orders", "input": {"orders": []}}], "", []
            ),
            RuntimeInvocation([], "", []),
        ]
    )
    monkeypatch.setattr("agents.harness_bridge.client.invoke_runtime_once", runtime_call)
    monkeypatch.setattr("agents.harness_bridge.orders._validate_orders", Mock(return_value=None))
    frames = Mock()
    monkeypatch.setattr("agents.harness_bridge.orders.write_frames", frames)

    result = orders_turn_handler(
        {
            "runtimeArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:runtime/austria",
            "harnessArn": "unused",
            "gameId": "game-123",
            "power": "AUSTRIA",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"orderRetryLimit": 2, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"power": "AUSTRIA", "orders": []}
    assert [call.kwargs["stage"] for call in runtime_call.call_args_list] == [
        "TURN",
        "CONFIRMATION",
    ]
    assert frames.call_args.args[1][0]["type"] == "ORDER_SUBMITTED"


def test_orders_turn_handler_recovers_move_destination_from_to_field(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": _tool_use_stream(
            "tool-1",
            "submit_orders",
            '{"orders":[{"type":"MOVE","location":"PAR","to":"BUR"}]}',
        )
    }
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    monkeypatch.setattr("agents.harness_bridge.orders._validate_orders", Mock(return_value=None))
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.orders.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = orders_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"orderRetryLimit": 2, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {
        "power": "FRANCE",
        "orders": [{"location": "PAR", "type": "MOVE", "destination": "BUR"}],
    }
    frames = write_frames_mock.call_args.args[1]
    assert frames[0]["payload"]["orders"] == [
        {"location": "PAR", "type": "MOVE", "destination": "BUR"}
    ]
    assert "used 'to' instead of 'destination'" in frames[0]["payload"]["warnings"][0]


def test_orders_turn_handler_recovers_move_destination_from_target_field(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": _tool_use_stream(
            "tool-1",
            "submit_orders",
            '{"orders":[{"type":"MOVE","location":"PAR","target":"BUR"}]}',
        )
    }
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    monkeypatch.setattr("agents.harness_bridge.orders._validate_orders", Mock(return_value=None))
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.orders.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = orders_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"orderRetryLimit": 2, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {
        "power": "FRANCE",
        "orders": [{"location": "PAR", "type": "MOVE", "destination": "BUR"}],
    }
    frames = write_frames_mock.call_args.args[1]
    assert frames[0]["payload"]["orders"] == [
        {"location": "PAR", "type": "MOVE", "destination": "BUR"}
    ]
    assert "used 'target' instead of 'destination'" in frames[0]["payload"]["warnings"][0]


def test_orders_turn_handler_recovers_move_destination_from_corrupted_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Observed on google.gemma-4-31b: the model uses 'destination-province' instead of
    'destination', with no 'to'/'target' alias present - recover generically by scanning
    sibling keys for one whose name contains 'destination'."""
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": _tool_use_stream(
            "tool-1",
            "submit_orders",
            '{"orders":[{"type":"MOVE","location":"PAR","destination-province":"BUR"}]}',
        )
    }
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    monkeypatch.setattr("agents.harness_bridge.orders._validate_orders", Mock(return_value=None))
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.orders.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = orders_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"orderRetryLimit": 2, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {
        "power": "FRANCE",
        "orders": [{"location": "PAR", "type": "MOVE", "destination": "BUR"}],
    }
    frames = write_frames_mock.call_args.args[1]
    assert frames[0]["payload"]["orders"] == [
        {"location": "PAR", "type": "MOVE", "destination": "BUR"}
    ]
    assert (
        "used 'destination-province' instead of 'destination'"
        in frames[0]["payload"]["warnings"][0]
    )


def test_orders_turn_handler_retries_move_with_no_recoverable_destination(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A MOVE with no destination and no 'to' fallback is left alone and rejected by
    `_validate_orders` like any other illegal order - it goes through the standard
    error-toolResult retry loop rather than being silently downgraded to HOLD."""
    harness_client = Mock()
    harness_client.invoke_harness.side_effect = [
        {
            "stream": _tool_use_stream(
                "tool-1", "submit_orders", '{"orders":[{"type":"MOVE","location":"PAR"}]}'
            )
        },
        {
            "stream": _tool_use_stream(
                "tool-2",
                "submit_orders",
                '{"orders":[{"type":"MOVE","location":"PAR","destination":"BUR"}]}',
            )
        },
        {
            "stream": _tool_use_stream(
                "tool-2",
                "submit_orders",
                '{"orders":[{"type":"MOVE","location":"PAR","destination":"BUR"}]}',
            )
        },
    ]
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    monkeypatch.setattr(
        "agents.harness_bridge.orders._validate_orders",
        Mock(side_effect=["PAR's MOVE order has no destination.", None]),
    )
    monkeypatch.setattr("agents.harness_bridge.orders.write_frames", Mock())
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", Mock())
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", Mock())

    result = orders_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"orderRetryLimit": 2, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {
        "power": "FRANCE",
        "orders": [{"type": "MOVE", "location": "PAR", "destination": "BUR"}],
    }
    assert harness_client.invoke_harness.call_count == 3
    retry_messages = harness_client.invoke_harness.call_args_list[1].kwargs["messages"]
    tool_result = retry_messages[1]["content"][0]["toolResult"]
    assert tool_result["status"] == "error"
    assert tool_result["content"][0]["text"] == "PAR's MOVE order has no destination."


def test_orders_retry_feedback_spells_out_order_fields_for_guessed_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kimi K2.6 on Ollama (game f40003d1) guessed `order`/`unit`/`to` and got back only
    "missing required field: type"; the retry feedback now names the expected fields."""
    harness_client = Mock()
    harness_client.invoke_harness.side_effect = [
        {
            "stream": _tool_use_stream(
                "tool-1",
                "submit_orders",
                '{"orders":[{"location":"PAR","order":"MOVE","to":"BUR","unit":"ARMY"}]}',
            )
        },
        {
            "stream": _tool_use_stream(
                "tool-2",
                "submit_orders",
                '{"orders":[{"type":"MOVE","location":"PAR","destination":"BUR"}]}',
            )
        },
        {"stream": _tool_use_stream("tool-3", "submit_orders", '{"orders":[]}')},
    ]
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    validate = Mock(side_effect=["Order is missing required field: type", None])
    monkeypatch.setattr("agents.harness_bridge.orders._validate_orders", validate)
    monkeypatch.setattr("agents.harness_bridge.orders.write_frames", Mock())
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", Mock())
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", Mock())

    result = orders_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"orderRetryLimit": 2, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result["orders"] == [{"type": "MOVE", "location": "PAR", "destination": "BUR"}]
    retry_messages = harness_client.invoke_harness.call_args_list[1].kwargs["messages"]
    feedback = retry_messages[1]["content"][0]["toolResult"]["content"][0]["text"]
    assert feedback.startswith(
        "Order is missing required field: type orders[0] uses unknown field(s) 'order', 'to', "
        "'unit' and is missing 'type'."
    )
    assert "'destination' (the target territory" in feedback
    # The engine still sees the raw order; the hint changes only the text sent to the model.
    assert validate.call_args_list[0].args[2] == [
        {"location": "PAR", "order": "MOVE", "to": "BUR", "unit": "ARMY"}
    ]


def test_orders_turn_handler_degrades_with_model_text_when_no_tool_use(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": [
            {
                "contentBlockDelta": {
                    "contentBlockIndex": 0,
                    "delta": {"text": "I pass this turn."},
                }
            },
        ]
    }
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.orders.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = orders_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"orderRetryLimit": 0, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"power": "FRANCE", "orders": []}
    frame = write_frames_mock.call_args.args[1][0]
    assert frame["type"] == "DEGRADED_EVENT"
    assert "I pass this turn." in frame["payload"]["detail"]


def test_orders_turn_handler_sends_success_toolresult_confirmation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.side_effect = [
        {
            "stream": _tool_use_stream(
                "tool-1", "submit_orders", '{"orders":[{"type":"HOLD","location":"PAR"}]}'
            )
        },
        {"stream": _tool_use_stream("tool-2", "diary_entry", "{}")},
    ]
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    monkeypatch.setattr("agents.harness_bridge.orders._validate_orders", Mock(return_value=None))
    monkeypatch.setattr("agents.harness_bridge.orders.write_frames", Mock())
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", Mock())
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", Mock())

    result = orders_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"orderRetryLimit": 2, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"power": "FRANCE", "orders": [{"type": "HOLD", "location": "PAR"}]}
    assert harness_client.invoke_harness.call_count == 2
    confirm_messages = harness_client.invoke_harness.call_args_list[1].kwargs["messages"]
    tool_result = confirm_messages[-1]["content"][0]["toolResult"]
    assert tool_result["toolUseId"] == "tool-1"
    assert tool_result["status"] == "success"
    assert tool_result["content"][0]["text"] == "Orders accepted and applied."


def test_orders_turn_survives_confirmation_call_client_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Regression: the confirmation call (second invoke) raising a ClientError - e.g. the
    # harness's streaming "maximum token limit" EventStreamError - must not degrade the turn,
    # because the orders were already validated before it ran. (Game 0a477edd, GERMANY
    # nova-pro: valid orders were clobbered by a HOLD fallback for exactly this reason.)
    # Mock only raises exception *instances* from a side_effect list.
    confirmation_failure = ClientError(
        {"Error": {"Code": "runtimeClientError", "Message": "maximum token limit"}},
        "InvokeHarness",
    )

    harness_client = Mock()
    harness_client.invoke_harness.side_effect = [
        {
            "stream": _tool_use_stream(
                "tool-1", "submit_orders", '{"orders":[{"type":"HOLD","location":"Berlin"}]}'
            )
        },
        confirmation_failure,
    ]
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    monkeypatch.setattr("agents.harness_bridge.orders._validate_orders", Mock(return_value=None))
    write_frames = Mock()
    monkeypatch.setattr("agents.harness_bridge.orders.write_frames", write_frames)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames)

    result = orders_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/germany",
            "gameId": "game-123",
            "power": "GERMANY",
            "gameState": {"map": "standard", "phase": "1901-FALL-MOVEMENT"},
            "config": {"timing": {"orderRetryLimit": 2, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"power": "GERMANY", "orders": [{"type": "HOLD", "location": "Berlin"}]}
    assert harness_client.invoke_harness.call_count == 2
    # The valid ORDER_SUBMITTED frame was written and NOT followed by a degraded fallback.
    frames = [call.args[1][0] for call in write_frames.call_args_list if len(call.args) > 1]
    assert any(f["type"] == "ORDER_SUBMITTED" for f in frames)
    assert not any(f["type"] == "DEGRADED_EVENT" for f in frames)


def test_retreats_turn_handler_sends_success_toolresult_confirmation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.side_effect = [
        {
            "stream": _tool_use_stream(
                "tool-1", "submit_orders", '{"orders":[{"type":"DISBAND","location":"PAR"}]}'
            )
        },
        {"stream": _tool_use_stream("tool-2", "diary_entry", "{}")},
    ]
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    monkeypatch.setattr(
        "agents.harness_bridge.retreats._validate_retreat_orders",
        Mock(return_value=None),
    )
    monkeypatch.setattr("agents.harness_bridge.retreats.write_frames", Mock())
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", Mock())
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", Mock())

    result = retreats_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": "1901-FALL-RETREAT"},
            "config": {"timing": {"orderRetryLimit": 2, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"power": "FRANCE", "orders": [{"type": "DISBAND", "location": "PAR"}]}
    assert harness_client.invoke_harness.call_count == 2
    confirm_messages = harness_client.invoke_harness.call_args_list[1].kwargs["messages"]
    tool_result = confirm_messages[-1]["content"][0]["toolResult"]
    assert tool_result["toolUseId"] == "tool-1"
    assert tool_result["status"] == "success"
    assert tool_result["content"][0]["text"] == "Retreat orders accepted and applied."


def test_builds_turn_handler_sends_success_toolresult_confirmation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.side_effect = [
        {
            "stream": _tool_use_stream(
                "tool-1",
                "submit_orders",
                '{"orders":[{"type":"BUILD","unitType":"ARMY","location":"PAR"}]}',
            )
        },
        {"stream": _tool_use_stream("tool-2", "diary_entry", "{}")},
    ]
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    monkeypatch.setattr(
        "agents.harness_bridge.builds._validate_builds_orders",
        Mock(return_value=None),
    )
    monkeypatch.setattr("agents.harness_bridge.builds.write_frames", Mock())
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", Mock())
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", Mock())

    result = builds_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "requiredCount": 1,
            "availableBuildLocations": [{"territory": "PAR", "army": "PAR"}],
            "gameState": {"map": "standard", "phase": "1901-WINTER-ADJUSTMENT"},
            "config": {"timing": {"orderRetryLimit": 2, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {
        "power": "FRANCE",
        "orders": [{"type": "BUILD", "unitType": "ARMY", "location": "PAR"}],
    }
    assert harness_client.invoke_harness.call_count == 2
    confirm_messages = harness_client.invoke_harness.call_args_list[1].kwargs["messages"]
    tool_result = confirm_messages[-1]["content"][0]["toolResult"]
    assert tool_result["toolUseId"] == "tool-1"
    assert tool_result["status"] == "success"
    assert tool_result["content"][0]["text"] == "Build orders accepted and applied."


def test_builds_turn_handler_recovers_unit_type_from_corrupted_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Observed: google.gemma-4-31b emits a corrupted 'unitType' key name (e.g. 'unitType
    softmax') for BUILD orders, leaving the real 'unitType' key missing - recover it from
    whichever sibling key actually holds 'ARMY'/'FLEET' instead of spending a retry."""
    harness_client = Mock()
    harness_client.invoke_harness.side_effect = [
        {
            "stream": _tool_use_stream(
                "tool-1",
                "submit_orders",
                '{"orders":[{"type":"BUILD","location":"Brest","unitType softmax":"FLEET"}]}',
            )
        },
        {"stream": _tool_use_stream("tool-2", "diary_entry", "{}")},
    ]
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    monkeypatch.setattr(
        "agents.harness_bridge.builds._validate_builds_orders",
        Mock(return_value=None),
    )
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.builds.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = builds_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "requiredCount": 1,
            "availableBuildLocations": [{"territory": "Brest", "fleet": "Brest"}],
            "gameState": {"map": "standard", "phase": "1901-WINTER-ADJUSTMENT"},
            "config": {"timing": {"orderRetryLimit": 2, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {
        "power": "FRANCE",
        "orders": [{"location": "Brest", "type": "BUILD", "unitType": "FLEET"}],
    }
    frames = write_frames_mock.call_args.args[1]
    assert frames[0]["payload"]["orders"] == [
        {"location": "Brest", "type": "BUILD", "unitType": "FLEET"}
    ]
    assert "used 'unitType softmax' instead of 'unitType'" in frames[0]["payload"]["warnings"][0]


def test_recover_build_unit_type_recovers_single_element_list_value() -> None:
    """Observed: google.gemma-4-26b-a4b (game 169e23fa) wraps the valid unit type in a
    single-element list under a corrupted key (e.g. ``{"unitType:": ["FLEET"]}``) - the
    sibling-key scan's exact-string match used to miss it; recover the element instead."""
    from agents.harness_bridge import _recover_build_unit_type

    orders, warnings = _recover_build_unit_type(
        "ENGLAND", [{"location": "Edinburgh", "type": "BUILD", "unitType:": ["FLEET"]}]
    )
    assert orders == [{"location": "Edinburgh", "type": "BUILD", "unitType": "FLEET"}]
    assert "used 'unitType:' instead of 'unitType'" in warnings[0]
    assert "treated as BUILD FLEET" in warnings[0]


def test_recover_build_unit_type_leaves_multi_element_lists_untouched() -> None:
    """A list with more than one element is not a confident unit-type recovery; leave the
    order as-is so validation rejects it through the normal retry path."""
    from agents.harness_bridge import _recover_build_unit_type

    original = [{"location": "Edinburgh", "type": "BUILD", "unitType:": ["ARMY", "FLEET"]}]
    orders, warnings = _recover_build_unit_type("ENGLAND", original)
    assert orders == original
    assert warnings == []


def test_extract_prompt_text_pulls_user_role_text_for_logging() -> None:
    """The "Invoking harness" log's flat `promptText` field must surface the actual instruction
    text sent to the model, so it can be read directly from a log entry without hand-parsing the
    nested `requestMessages` content-block JSON."""
    from agents.harness_bridge.client import _extract_prompt_text

    messages = [
        {"role": "user", "content": [{"text": "It is your winter adjustment phase."}]},
        {
            "role": "assistant",
            "content": [{"toolUse": {"toolUseId": "call-1", "name": "submit_orders", "input": {}}}],
        },
        {
            "role": "user",
            "content": [{"toolResult": {"toolUseId": "call-1", "status": "error", "content": []}}],
        },
    ]
    assert _extract_prompt_text(messages) == "It is your winter adjustment phase."


def test_builds_turn_handler_recovers_build_order_missing_type(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Observed: qwen.qwen3-32b omits the 'type' key entirely for BUILD orders (e.g.
    {"unitType": "ARMY", "location": "Moscow"}) - infer 'BUILD' from the presence of
    'unitType' rather than rejecting it as "Your None order ... is illegal"."""
    harness_client = Mock()
    harness_client.invoke_harness.side_effect = [
        {
            "stream": _tool_use_stream(
                "tool-1",
                "submit_orders",
                '{"orders":[{"unitType":"ARMY","location":"Moscow"}]}',
            )
        },
        {"stream": _tool_use_stream("tool-2", "diary_entry", "{}")},
    ]
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    monkeypatch.setattr(
        "agents.harness_bridge.builds._validate_builds_orders",
        Mock(return_value=None),
    )
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.builds.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = builds_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/russia",
            "gameId": "game-123",
            "power": "RUSSIA",
            "requiredCount": 1,
            "availableBuildLocations": [{"territory": "Moscow", "army": "Moscow"}],
            "gameState": {"map": "standard", "phase": "1901-WINTER-ADJUSTMENT"},
            "config": {"timing": {"orderRetryLimit": 2, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {
        "power": "RUSSIA",
        "orders": [{"unitType": "ARMY", "location": "Moscow", "type": "BUILD"}],
    }
    frames = write_frames_mock.call_args.args[1]
    assert frames[0]["payload"]["orders"] == [
        {"unitType": "ARMY", "location": "Moscow", "type": "BUILD"}
    ]
    assert "was missing 'type'; treated as BUILD" in frames[0]["payload"]["warnings"][0]


def test_builds_turn_handler_retries_when_model_writes_tool_call_as_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness_client = Mock()
    text_only_stream = [
        {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": "```json\n{}\n```"}}}
    ]
    harness_client.invoke_harness.side_effect = [
        {"stream": text_only_stream},
        {
            "stream": _tool_use_stream(
                "tool-1",
                "submit_orders",
                '{"orders":[{"type":"BUILD","unitType":"ARMY","location":"Ankara"}]}',
            )
        },
        {"stream": _tool_use_stream("tool-2", "diary_entry", "{}")},
    ]
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    monkeypatch.setattr(
        "agents.harness_bridge.builds._validate_builds_orders",
        Mock(return_value=None),
    )
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.builds.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = builds_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/turkey",
            "gameId": "game-123",
            "power": "TURKEY",
            "requiredCount": 1,
            "availableBuildLocations": [{"territory": "Ankara", "army": "Ankara"}],
            "gameState": {"map": "standard", "phase": "1901-WINTER-ADJUSTMENT"},
            "config": {"timing": {"orderRetryLimit": 2, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {
        "power": "TURKEY",
        "orders": [{"type": "BUILD", "unitType": "ARMY", "location": "Ankara"}],
    }
    assert harness_client.invoke_harness.call_count == 3
    retry_messages = harness_client.invoke_harness.call_args_list[1].kwargs["messages"]
    assert retry_messages == [
        {
            "role": "user",
            "content": [
                {
                    "text": (
                        "Harness returned no tool use. Output was: '```json\\n{}\\n```' You must "
                        "invoke the tool directly via tool-calling - do not write the call or "
                        "its arguments as plain text or inside a code block."
                    )
                }
            ],
        }
    ]
    frames = write_frames_mock.call_args.args[1]
    assert frames[0]["type"] == "ORDER_SUBMITTED"


def test_narrator_turn_handler_writes_narration_frame_on_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": _tool_use_stream(
            "tool-1",
            "narrate",
            '{"overview":"Fleets clash in the Channel.",'
            '"countries":[{"power":"FRANCE","note":"Bold push into Belgium."}],'
            '"opportunities":["Grab the Channel supply centers"],'
            '"summary":"Turmoil."}',
        )
    }
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.narrator.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = narrator_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/narrator",
            "gameId": "game-123",
            "gameState": {"map": "standard", "phase": "1901-FALL-MOVEMENT"},
            "isWelcome": False,
            "previousSummary": "Peace reigned.",
            "config": {"timing": {"modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result["narrativeSummary"] == "Turmoil."
    assert "Fleets clash in the Channel." in result["narration"]
    # The narrate call is closed with a success toolResult, not left to read "Tool was interrupted".
    confirmation = harness_client.invoke_harness.call_args_list[1].kwargs["messages"]
    tool_result = confirmation[1]["content"][0]["toolResult"]
    assert tool_result["status"] == "success"
    assert tool_result["content"][0]["text"] == "Narration recorded."
    assert "FRANCE: Bold push into Belgium." in result["narration"]
    assert "Grab the Channel supply centers" in result["narration"]
    frame = write_frames_mock.call_args.args[1][0]
    assert frame["type"] == "NARRATION"
    assert frame["payload"]["overview"] == "Fleets clash in the Channel."
    assert frame["payload"]["countries"] == [{"power": "FRANCE", "note": "Bold push into Belgium."}]
    assert frame["payload"]["opportunities"] == ["Grab the Channel supply centers"]
    assert frame["payload"]["summary"] == "Turmoil."


def test_narrator_turn_handler_degrades_to_skip_after_missing_narrate_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": _tool_use_stream("tool-1", "diary_entry", "{}")
    }
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.narrator.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = narrator_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/narrator",
            "gameId": "game-123",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "resolution": {},
            "previousSummary": "Peace reigned.",
            "config": {"timing": {"modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"narrativeSummary": "Peace reigned.", "narration": ""}
    # Missing `narrate` call now retries a bounded number of times before degrading
    # to SKIP (issue #43), emitting a DEGRADED_EVENT instead of silently no-op'ing.
    assert harness_client.invoke_harness.call_count == _MAX_DIARY_NARRATOR_RETRY_ATTEMPTS + 1
    (frame,) = write_frames_mock.call_args.args[1]
    assert frame["type"] == "DEGRADED_EVENT"
    assert frame["payload"]["power"] == "NARRATOR"
    assert frame["payload"]["stage"] == "NARRATION"
    assert frame["payload"]["reason"] == "MALFORMED_OUTPUT"
    assert frame["payload"]["fallback"] == "SKIP"
    assert "narrate" in frame["payload"]["detail"]


def test_narrator_turn_handler_retries_then_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    # A confused first reply (no narrate call) gets one corrective re-ask, after which the model
    # complies. Regression guard for issue #43: a single confused response must not degrade.
    harness_client = Mock()
    harness_client.invoke_harness.side_effect = [
        {"stream": _tool_use_stream("tool-1", "diary_entry", "{}")},
        {
            "stream": _tool_use_stream(
                "tool-2",
                "narrate",
                '{"overview":"Fleets clash in the Channel.","summary":"Turmoil."}',
            )
        },
    ]
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    monkeypatch.setattr("agents.harness_bridge.narrator._send_confirmation", Mock())
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.narrator.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = narrator_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/narrator",
            "gameId": "game-123",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "previousSummary": "Peace reigned.",
            "config": {"timing": {"modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result["narrativeSummary"] == "Turmoil."
    assert harness_client.invoke_harness.call_count == 2
    # The Runtime keeps no narrator session, so the retry replays the prompt, the assistant's
    # off-tool call and an error toolResult nudge.
    retry_messages = harness_client.invoke_harness.call_args_list[1].kwargs["messages"]
    assert [message["role"] for message in retry_messages] == ["user", "assistant", "user"]
    assert retry_messages[1]["content"][0]["toolUse"]["name"] == "diary_entry"
    tool_result = retry_messages[2]["content"][0]["toolResult"]
    assert tool_result["status"] == "error"
    assert "narrate" in tool_result["content"][0]["text"]
    (frame,) = write_frames_mock.call_args.args[1]
    assert frame["type"] == "NARRATION"


def test_narrator_turn_handler_degrades_on_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.side_effect = ReadTimeoutError(
        endpoint_url="https://example.test"
    )
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.narrator.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = narrator_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/narrator",
            "gameId": "game-123",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "resolution": {},
            "previousSummary": "Peace reigned.",
            "config": {"timing": {"modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"narrativeSummary": "Peace reigned.", "narration": ""}
    frame = write_frames_mock.call_args.args[1][0]
    assert frame["type"] == "DEGRADED_EVENT"
    assert frame["payload"]["power"] == "NARRATOR"
    assert frame["payload"]["reason"] == "TIMEOUT"
    assert frame["payload"]["detail"] == "The model did not answer within the 90s call limit."
    assert frame["payload"]["fallback"] == "SKIP"
    assert frame["payload"]["stage"] == "NARRATION"


def test_narrator_turn_handler_degrades_on_malformed_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": [
            {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": "no tool call"}}}
        ]
    }
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.narrator.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = narrator_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/narrator",
            "gameId": "game-123",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "resolution": {},
            "previousSummary": "Peace reigned.",
            "config": {"timing": {"modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"narrativeSummary": "Peace reigned.", "narration": ""}
    frame = write_frames_mock.call_args.args[1][0]
    assert frame["type"] == "DEGRADED_EVENT"
    assert frame["payload"]["reason"] == "MALFORMED_OUTPUT"
    assert "no tool call" in frame["payload"]["detail"]


def test_narrator_turn_handler_rejects_degenerate_output_then_succeeds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Issue #52: a degenerate near-empty overview/summary must be re-asked, not persisted as-is,
    # since narrativeSummary/narration propagate into every subsequent negotiation prompt.
    harness_client = Mock()
    harness_client.invoke_harness.side_effect = [
        {"stream": _tool_use_stream("tool-1", "narrate", '{"overview":"","summary":""}')},
        {
            "stream": _tool_use_stream(
                "tool-2",
                "narrate",
                '{"overview":"Fleets clash in the Channel.","summary":"Turmoil."}',
            )
        },
    ]
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.narrator._send_confirmation", Mock())
    monkeypatch.setattr("agents.harness_bridge.narrator.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = narrator_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/narrator",
            "gameId": "game-123",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "previousSummary": "Peace reigned.",
            "config": {"timing": {"modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result["narrativeSummary"] == "Turmoil."
    assert harness_client.invoke_harness.call_count == 2
    retry_msgs = harness_client.invoke_harness.call_args_list[1].kwargs["messages"]
    assert [message["role"] for message in retry_msgs] == ["user", "assistant", "user"]
    tool_result = retry_msgs[2]["content"][0]["toolResult"]
    assert tool_result["status"] == "error"
    assert "too brief" in tool_result["content"][0]["text"]


def test_narrator_turn_handler_degrades_after_repeated_degenerate_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": _tool_use_stream("tool-1", "narrate", '{"overview":".","summary":"."}')
    }
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.narrator.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = narrator_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/narrator",
            "gameId": "game-123",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "previousSummary": "Peace reigned.",
            "config": {"timing": {"modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"narrativeSummary": "Peace reigned.", "narration": ""}
    assert harness_client.invoke_harness.call_count == 3
    frame = write_frames_mock.call_args.args[1][0]
    assert frame["type"] == "DEGRADED_EVENT"
    assert frame["payload"]["reason"] == "MALFORMED_OUTPUT"
    assert "too brief" in frame["payload"]["detail"]


def test_diary_turn_handler_writes_diary_entry_frame_on_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": _tool_use_stream(
            "tool-1", "diary_entry", '{"summary":"Held the line.","plan":"Push east next."}'
        )
    }
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.diary.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = diary_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"written": True}
    # The diary call is closed with a success toolResult, not left to read "Tool was interrupted".
    confirmation = harness_client.invoke_harness.call_args_list[1].kwargs["messages"]
    tool_result = confirmation[1]["content"][0]["toolResult"]
    assert tool_result["status"] == "success"
    assert tool_result["content"][0]["text"] == "Diary recorded."
    frame = write_frames_mock.call_args.args[1][0]
    assert frame["type"] == "DIARY_ENTRY"
    assert frame["payload"] == {
        "power": "FRANCE",
        "summary": "Held the line.",
        "plan": "Push east next.",
    }


def test_diary_turn_handler_degrades_to_skip_after_missing_diary_entry_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": _tool_use_stream("tool-1", "narrate", "{}")
    }
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.diary.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = diary_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"written": False}
    # Missing `diary_entry` call now retries a bounded number of times before degrading
    # to SKIP (issue #43), emitting a DEGRADED_EVENT instead of silently no-op'ing.
    assert harness_client.invoke_harness.call_count == _MAX_DIARY_NARRATOR_RETRY_ATTEMPTS + 1
    (frame,) = write_frames_mock.call_args.args[1]
    assert frame["type"] == "DEGRADED_EVENT"
    assert frame["payload"]["power"] == "FRANCE"
    assert frame["payload"]["stage"] == "DIARY"
    assert frame["payload"]["reason"] == "MALFORMED_OUTPUT"
    assert frame["payload"]["fallback"] == "SKIP"
    assert "diary_entry" in frame["payload"]["detail"]


def test_diary_turn_handler_retries_then_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    # A confused first reply (no diary_entry call) gets one corrective re-ask, after which the
    # model complies. Regression guard for issue #43: a single confused response must not
    # silently produce an empty diary.
    harness_client = Mock()
    harness_client.invoke_harness.side_effect = [
        {"stream": _tool_use_stream("tool-1", "narrate", "{}")},
        {
            "stream": _tool_use_stream(
                "tool-2", "diary_entry", '{"summary":"Held the line.","plan":"Push east next."}'
            )
        },
    ]
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.diary._send_confirmation", Mock())
    monkeypatch.setattr("agents.harness_bridge.diary.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = diary_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"written": True}
    assert harness_client.invoke_harness.call_count == 2
    # The retry replays the assistant's off-tool call plus an error toolResult nudge.
    retry_messages = harness_client.invoke_harness.call_args_list[1].kwargs["messages"]
    assert retry_messages[0]["content"][0]["toolUse"]["name"] == "narrate"
    tool_result = retry_messages[1]["content"][0]["toolResult"]
    assert tool_result["status"] == "error"
    assert "diary_entry" in tool_result["content"][0]["text"]
    (frame,) = write_frames_mock.call_args.args[1]
    assert frame["type"] == "DIARY_ENTRY"


def test_diary_turn_handler_degrades_on_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.side_effect = ReadTimeoutError(
        endpoint_url="https://example.test"
    )
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.diary.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = diary_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"written": False}
    frame = write_frames_mock.call_args.args[1][0]
    assert frame["type"] == "DEGRADED_EVENT"
    assert frame["payload"]["power"] == "FRANCE"
    assert frame["payload"]["reason"] == "TIMEOUT"
    assert frame["payload"]["detail"] == "The model did not answer within the 90s call limit."
    assert frame["payload"]["fallback"] == "SKIP"
    assert frame["payload"]["stage"] == "DIARY"


def test_diary_turn_handler_degrades_on_malformed_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": [
            {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": "no tool call"}}}
        ]
    }
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.diary.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = diary_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"written": False}
    frame = write_frames_mock.call_args.args[1][0]
    assert frame["type"] == "DEGRADED_EVENT"
    assert frame["payload"]["reason"] == "MALFORMED_OUTPUT"
    assert "no tool call" in frame["payload"]["detail"]


def test_diary_turn_handler_rejects_degenerate_summary_then_succeeds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.side_effect = [
        {"stream": _tool_use_stream("tool-1", "diary_entry", '{"summary":".","plan":"."}')},
        {
            "stream": _tool_use_stream(
                "tool-2",
                "diary_entry",
                '{"summary":"Held the line all spring.","plan":"Push east next turn."}',
            )
        },
    ]
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.diary._send_confirmation", Mock())
    monkeypatch.setattr("agents.harness_bridge.diary.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = diary_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"written": True}
    assert harness_client.invoke_harness.call_count == 2
    retry_messages = harness_client.invoke_harness.call_args_list[1].kwargs["messages"]
    tool_result = retry_messages[1]["content"][0]["toolResult"]
    assert tool_result["status"] == "error"
    assert "too brief" in tool_result["content"][0]["text"]
    assert "diary_entry" in tool_result["content"][0]["text"]
    (frame,) = write_frames_mock.call_args.args[1]
    assert frame["type"] == "DIARY_ENTRY"
    assert frame["payload"]["summary"] == "Held the line all spring."
    assert frame["payload"]["plan"] == "Push east next turn."


def test_diary_turn_handler_degrades_after_repeated_degenerate_summaries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": _tool_use_stream("tool-1", "diary_entry", '{"summary":".","plan":"."}')
    }
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.diary.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = diary_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"written": False}
    assert harness_client.invoke_harness.call_count == 3
    frame = write_frames_mock.call_args.args[1][0]
    assert frame["type"] == "DEGRADED_EVENT"
    assert frame["payload"]["reason"] == "MALFORMED_OUTPUT"
    assert "too brief" in frame["payload"]["detail"]
    assert frame["payload"]["fallback"] == "SKIP"


def _run_diary_or_narrator(
    monkeypatch: pytest.MonkeyPatch, handler: Any, tool: str, tool_input: dict[str, str]
) -> tuple[Any, Mock, list[dict[str, Any]]]:
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": _tool_use_stream("tool-1", tool, json.dumps(tool_input))
    }
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    write_frames_mock = Mock()
    for module in ("diary", "narrator", "degrade"):
        monkeypatch.setattr(f"agents.harness_bridge.{module}.write_frames", write_frames_mock)

    result = handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/x",
            "gameId": "game-123",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"modelCallTimeoutSeconds": 90}},
        },
        None,
    )
    frames = [frame for call in write_frames_mock.call_args_list for frame in call.args[1]]
    return result, harness_client, frames


@pytest.mark.parametrize(("length", "accepted"), [(9, False), (10, True)])
def test_diary_summary_minimum_length_boundary(
    monkeypatch: pytest.MonkeyPatch, length: int, accepted: bool
) -> None:
    result, client, frames = _run_diary_or_narrator(
        monkeypatch, diary_turn_handler, "diary_entry", {"summary": "x" * length, "plan": "p"}
    )

    assert result == {"written": accepted}
    assert [frame["type"] for frame in frames] == ["DIARY_ENTRY" if accepted else "DEGRADED_EVENT"]
    # An accepted entry costs the call plus its confirmation; a rejected one is re-asked.
    assert client.invoke_harness.call_count == (2 if accepted else 3)


@pytest.mark.parametrize(("length", "accepted"), [(2, False), (3, True)])
@pytest.mark.parametrize("short_field", ["overview", "summary"])
def test_narration_fields_minimum_length_boundary(
    monkeypatch: pytest.MonkeyPatch, length: int, accepted: bool, short_field: str
) -> None:
    narration = {"overview": "o" * 20, "summary": "s" * 20, short_field: "x" * length}
    _, client, frames = _run_diary_or_narrator(
        monkeypatch, narrator_turn_handler, "narrate", narration
    )

    assert [frame["type"] for frame in frames] == ["NARRATION" if accepted else "DEGRADED_EVENT"]
    assert client.invoke_harness.call_count == (2 if accepted else 3)


def test_orders_turn_handler_replays_last_toolUse_turn_on_illegal_order_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.side_effect = [
        {
            "stream": _tool_use_stream(
                "tool-1",
                "submit_orders",
                '{"orders":[{"type":"MOVE","location":"PAR","destination":"MAR"}]}',
            )
        },
        {
            "stream": _tool_use_stream(
                "tool-2", "submit_orders", '{"orders":[{"type":"HOLD","location":"PAR"}]}'
            )
        },
        {
            "stream": _tool_use_stream(
                "tool-3", "submit_orders", '{"orders":[{"type":"HOLD","location":"PAR"}]}'
            )
        },
    ]
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    monkeypatch.setattr(
        "agents.harness_bridge.orders._validate_orders",
        Mock(side_effect=["PAR cannot move to MAR: not adjacent.", None]),
    )
    monkeypatch.setattr("agents.harness_bridge.orders.write_frames", Mock())
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", Mock())
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", Mock())

    result = orders_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"orderRetryLimit": 2, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"power": "FRANCE", "orders": [{"type": "HOLD", "location": "PAR"}]}
    assert harness_client.invoke_harness.call_count == 3
    retry_messages = harness_client.invoke_harness.call_args_list[1].kwargs["messages"]
    # The Harness session doesn't reliably have the assistant's toolUse turn recorded yet by
    # the immediately-following retry, so it must be replayed - but no earlier history/context.
    assert len(retry_messages) == 2
    assert retry_messages[0] == {
        "role": "assistant",
        "content": [
            {
                "toolUse": {
                    "toolUseId": "tool-1",
                    "name": "submit_orders",
                    "input": {
                        "orders": [{"type": "MOVE", "location": "PAR", "destination": "MAR"}]
                    },
                }
            }
        ],
    }
    assert retry_messages[1]["role"] == "user"
    tool_result = retry_messages[1]["content"][0]["toolResult"]
    assert tool_result["toolUseId"] == "tool-1"
    assert tool_result["status"] == "error"
    assert tool_result["content"][0]["text"] == "PAR cannot move to MAR: not adjacent."


def test_orders_turn_handler_degrades_to_hold_after_missing_submit_orders(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": _tool_use_stream("tool-1", "diary_entry", "{}")
    }
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.orders.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = orders_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"orderRetryLimit": 0, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"power": "FRANCE", "orders": []}
    frames = write_frames_mock.call_args.args[1]
    assert frames[0]["type"] == "DEGRADED_EVENT"
    assert frames[0]["payload"]["reason"] == "MALFORMED_OUTPUT"
    assert frames[0]["payload"]["fallback"] == "HOLD"
    assert frames[0]["payload"]["stage"] == "ORDERS"


# --- issue #32: a submit_orders call whose input is missing the "orders" key -----------------
# Previously this raised a raw KeyError that escaped to Step Functions and was mislabelled
# TIMEOUT by the States.ALL catch. It is now treated like a missing submit_orders call:
# an in-session toolResult correction, degrading to MALFORMED_OUTPUT at the retry limit.


def test_orders_turn_handler_degrades_when_orders_key_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness_client = Mock()
    # submit_orders is present but its input carries no "orders" key (the order text went to the
    # free-text body) - the exact shape that used to raise KeyError: 'orders'.
    harness_client.invoke_harness.return_value = {
        "stream": _tool_use_stream("tool-1", "submit_orders", "{}")
    }
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.orders.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = orders_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"orderRetryLimit": 0, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"power": "FRANCE", "orders": []}
    frames = write_frames_mock.call_args.args[1]
    assert frames[0]["type"] == "DEGRADED_EVENT"
    assert frames[0]["payload"]["reason"] == "MALFORMED_OUTPUT"
    assert frames[0]["payload"]["fallback"] == "HOLD"
    assert frames[0]["payload"]["stage"] == "ORDERS"


def test_orders_turn_handler_corrects_then_succeeds_when_orders_key_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.side_effect = [
        {"stream": _tool_use_stream("tool-1", "submit_orders", "{}")},
        {
            "stream": _tool_use_stream(
                "tool-2", "submit_orders", '{"orders":[{"type":"HOLD","location":"PAR"}]}'
            )
        },
    ]
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    monkeypatch.setattr("agents.harness_bridge.orders._validate_orders", Mock(return_value=None))
    monkeypatch.setattr("agents.harness_bridge.orders._send_confirmation", Mock())
    monkeypatch.setattr("agents.harness_bridge.orders.write_frames", Mock())
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", Mock())
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", Mock())

    result = orders_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"orderRetryLimit": 1, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"power": "FRANCE", "orders": [{"type": "HOLD", "location": "PAR"}]}
    # First attempt was corrected in-session (toolResult), second attempt succeeded - no degrade.
    assert harness_client.invoke_harness.call_count == 2
    retry_messages = harness_client.invoke_harness.call_args_list[1].kwargs["messages"]
    assert retry_messages[0]["role"] == "assistant"
    assert retry_messages[1]["content"][0]["toolResult"]["status"] == "error"


def test_retreats_turn_handler_degrades_when_orders_key_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": _tool_use_stream("tool-1", "submit_orders", "{}")
    }
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.retreats.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = retreats_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": "1901-SPRING-RETREAT"},
            "config": {"timing": {"orderRetryLimit": 0, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"power": "FRANCE", "orders": []}
    frames = write_frames_mock.call_args.args[1]
    assert frames[0]["payload"]["reason"] == "MALFORMED_OUTPUT"
    assert frames[0]["payload"]["fallback"] == "DISBAND"
    assert frames[0]["payload"]["stage"] == "RETREATS"


def test_builds_turn_handler_degrades_when_orders_key_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": _tool_use_stream("tool-1", "submit_orders", "{}")
    }
    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(return_value=harness_client))
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.builds.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = builds_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": "1901-WINTER-ADJUSTMENT"},
            "config": {"timing": {"orderRetryLimit": 0, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"power": "FRANCE", "orders": []}
    frames = write_frames_mock.call_args.args[1]
    assert frames[0]["payload"]["reason"] == "MALFORMED_OUTPUT"
    assert frames[0]["payload"]["fallback"] == "SKIP"
    assert frames[0]["payload"]["stage"] == "BUILDS"


# --- issue #32 safety net: an uncaught exception degrades, never mislabels as TIMEOUT --------


def test_orders_safety_net_degrades_unexpected_error(monkeypatch: pytest.MonkeyPatch) -> None:
    # Simulate an unexpected exception escaping the core handler (e.g. a stray KeyError from some
    # future code path). The safety net must degrade with a distinct reason, not TIMEOUT.
    monkeypatch.setattr(
        "agents.harness_bridge.orders._invoke_once",
        Mock(side_effect=KeyError("orders")),
    )
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.orders.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = orders_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"orderRetryLimit": 0, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"power": "FRANCE", "orders": []}
    frames = write_frames_mock.call_args.args[1]
    assert frames[0]["type"] == "DEGRADED_EVENT"
    assert frames[0]["payload"]["reason"] == "UNEXPECTED_ERROR"
    assert frames[0]["payload"]["fallback"] == "HOLD"
    assert "KeyError" in frames[0]["payload"]["detail"]


def test_orders_safety_net_degrades_a_busy_runtime_agent_as_agent_busy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Neither a timeout nor throttling: no retry, and a reason of its own in the degraded signal.
    monkeypatch.setattr(
        "agents.harness_bridge.orders._invoke_once",
        Mock(side_effect=AgentBusyError("Runtime agent was still busy")),
    )
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.orders.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = orders_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"orderRetryLimit": 0, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"power": "FRANCE", "orders": []}
    payload = write_frames_mock.call_args.args[1][0]["payload"]
    assert payload["reason"] == "AGENT_BUSY"
    assert payload["fallback"] == "HOLD"
    assert "busy" in payload["detail"]


def test_orders_safety_net_reraises_bedrock_throttling_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # BedrockThrottlingError must propagate to Step Functions so the addRetry policy can kick in -
    # the safety net must NOT swallow it into a degraded frame.
    monkeypatch.setattr(
        "agents.harness_bridge.orders._invoke_once",
        Mock(side_effect=BedrockThrottlingError("ThrottlingException")),
    )
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.orders.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    with pytest.raises(BedrockThrottlingError):
        orders_turn_handler(
            {
                "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
                "gameId": "game-123",
                "power": "FRANCE",
                "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
                "config": {"timing": {"orderRetryLimit": 0, "modelCallTimeoutSeconds": 90}},
            },
            None,
        )

    write_frames_mock.assert_not_called()


def test_negotiation_safety_net_degrades_unexpected_error(monkeypatch: pytest.MonkeyPatch) -> None:
    # Issue #51: negotiation_turn_handler was previously exported unwrapped by _safety_net, so an
    # unexpected exception would surface as a misleading TIMEOUT via the SFN States.ALL catch.
    monkeypatch.setattr(
        "agents.harness_bridge.negotiation.load_inbox",
        Mock(side_effect=KeyError("inbox")),
    )
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.negotiation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = negotiation_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "round": 2,
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"written": 0, "ready": False}
    frame = write_frames_mock.call_args.args[1][0]
    assert frame["type"] == "DEGRADED_EVENT"
    assert frame["payload"]["reason"] == "UNEXPECTED_ERROR"
    assert frame["payload"]["fallback"] == "SKIP"
    assert frame["payload"]["round"] == 2


def test_narrator_safety_net_degrades_unexpected_error(monkeypatch: pytest.MonkeyPatch) -> None:
    # Issue #51: narrator_turn_handler has no `power`, so its safety net must call the
    # previousSummary-shaped _write_narrator_degraded rather than the standard signature.
    monkeypatch.setattr(
        "agents.harness_bridge.narrator._invoke_once",
        Mock(side_effect=KeyError("narrate")),
    )
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.narrator.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = narrator_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/narrator",
            "gameId": "game-123",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "previousSummary": "Peace reigned.",
            "config": {"timing": {"modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"narrativeSummary": "Peace reigned.", "narration": ""}
    frame = write_frames_mock.call_args.args[1][0]
    assert frame["type"] == "DEGRADED_EVENT"
    assert frame["payload"]["reason"] == "UNEXPECTED_ERROR"
    assert frame["payload"]["fallback"] == "SKIP"
    assert frame["payload"]["power"] == "NARRATOR"


def test_diary_safety_net_degrades_unexpected_error(monkeypatch: pytest.MonkeyPatch) -> None:
    # Issue #51: diary_turn_handler was previously exported unwrapped by _safety_net.
    monkeypatch.setattr(
        "agents.harness_bridge.diary._invoke_once",
        Mock(side_effect=KeyError("diary")),
    )
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.diary.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = diary_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"written": False}
    frame = write_frames_mock.call_args.args[1][0]
    assert frame["type"] == "DEGRADED_EVENT"
    assert frame["payload"]["reason"] == "UNEXPECTED_ERROR"
    assert frame["payload"]["fallback"] == "SKIP"


# --- issue #34 salvage + issue #33 build-forfeit re-ask -------------------------------------


def _lambda_partial_client(results: list[dict[str, Any]]) -> Mock:
    """A boto3 'lambda' client whose invoke() returns per-order partial-validation results."""
    lambda_client = Mock()
    lambda_client.invoke.return_value = {
        "Payload": io.BytesIO(json.dumps({"results": results}).encode("utf-8"))
    }
    return lambda_client


_BLD_XXX = {"type": "BUILD", "unitType": "ARMY", "location": "XXX"}
_DIS_XXX = {"type": "DISBAND", "location": "XXX"}
_ERR_TERR = "'XXX' is not a valid territory name."


def _patch_boto3(
    harness_client: Mock, lambda_client: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Route boto3.client('lambda') to the engine mock and 'bedrock-agentcore' to the harness."""

    def _client(service: str, *args: Any, **kwargs: Any) -> Mock:
        return lambda_client if service == "lambda" else harness_client

    monkeypatch.setattr("agents.harness_bridge.boto3.client", Mock(side_effect=_client))


def test_orders_turn_handler_salvages_valid_subset_on_final_attempt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    valid_order = {"type": "HOLD", "location": "PAR"}
    invalid_order = {"type": "MOVE", "location": "PAR", "destination": "XXX"}
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": _tool_use_stream(
            "tool-1",
            "submit_orders",
            json.dumps({"orders": [valid_order, invalid_order]}),
        )
    }
    _patch_boto3(
        harness_client,
        _lambda_partial_client(
            [
                {"order": valid_order, "error": None},
                {"order": invalid_order, "error": "'XXX' is not a legal destination."},
            ]
        ),
        monkeypatch,
    )
    monkeypatch.setenv("ENGINE_FUNCTION_NAME", "engine")
    monkeypatch.setattr(
        "agents.harness_bridge.orders._validate_orders", Mock(return_value="…one order is illegal…")
    )
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.orders.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = orders_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"orderRetryLimit": 0, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {
        "power": "FRANCE",
        "orders": [valid_order],
        "rejected": [
            {
                "order": invalid_order,
                "reason": "'XXX' is not a legal destination.",
                "attributedTo": "AGENT",
                "classification": "UNKNOWN",
                "outcome": "INVALID",
            }
        ],
    }
    frames = write_frames_mock.call_args.args[1]
    assert frames[0]["type"] == "DEGRADED_EVENT"
    assert frames[0]["payload"]["reason"] == "ILLEGAL_ORDER"
    assert frames[0]["payload"]["fallback"] == "SALVAGE"
    assert frames[0]["payload"]["stage"] == "ORDERS"
    assert frames[0]["payload"]["orders"] == [valid_order]
    assert len(frames[0]["payload"]["rejected"]) == 1
    assert frames[0]["payload"]["rejected"][0]["attributedTo"] == "AGENT"
    assert frames[0]["payload"]["rejected"][0]["outcome"] == "INVALID"


def test_orders_turn_handler_degrades_when_nothing_salvageable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bad_order = {"type": "MOVE", "location": "PAR", "destination": "XXX"}
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": _tool_use_stream("tool-1", "submit_orders", json.dumps({"orders": [bad_order]}))
    }
    _patch_boto3(
        harness_client,
        _lambda_partial_client(
            [{"order": bad_order, "error": "'XXX' is not a legal destination."}]
        ),
        monkeypatch,
    )
    monkeypatch.setenv("ENGINE_FUNCTION_NAME", "engine")
    monkeypatch.setattr(
        "agents.harness_bridge.orders._validate_orders",
        Mock(return_value="…illegal…"),
    )
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.orders.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = orders_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"orderRetryLimit": 0, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"power": "FRANCE", "orders": []}
    frames = write_frames_mock.call_args.args[1]
    assert frames[0]["type"] == "DEGRADED_EVENT"
    assert frames[0]["payload"]["reason"] == "ILLEGAL_ORDER"
    assert frames[0]["payload"]["fallback"] == "HOLD"
    assert frames[0]["payload"]["stage"] == "ORDERS"
    # ADR test 3: fully illegal sheet persists every rejected AGENT/*/INVALID record
    assert len(frames[0]["payload"]["rejected"]) == 1
    assert frames[0]["payload"]["rejected"][0]["order"] == bad_order
    assert frames[0]["payload"]["rejected"][0]["attributedTo"] == "AGENT"
    assert frames[0]["payload"]["rejected"][0]["classification"] == "UNKNOWN"
    assert frames[0]["payload"]["rejected"][0]["outcome"] == "INVALID"


def test_orders_turn_handler_degrade_frame_carries_recovery_warnings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A recovery (e.g. 'to' -> 'destination') can still end in a degraded turn when the
    rebuilt order is illegal; the DEGRADED_EVENT frame must carry the recovery warning so
    these recoveries remain countable after the game, not just on the accept path."""
    bad_order = {"type": "MOVE", "location": "PAR", "to": "XXX"}
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": _tool_use_stream("tool-1", "submit_orders", json.dumps({"orders": [bad_order]}))
    }
    _patch_boto3(
        harness_client,
        _lambda_partial_client(
            [{"order": bad_order, "error": "'XXX' is not a legal destination."}]
        ),
        monkeypatch,
    )
    monkeypatch.setenv("ENGINE_FUNCTION_NAME", "engine")
    monkeypatch.setattr(
        "agents.harness_bridge.orders._validate_orders",
        Mock(return_value="…illegal…"),
    )
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.orders.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = orders_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"orderRetryLimit": 0, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"power": "FRANCE", "orders": []}
    frames = write_frames_mock.call_args.args[1]
    assert frames[0]["type"] == "DEGRADED_EVENT"
    assert frames[0]["payload"]["reason"] == "ILLEGAL_ORDER"
    assert frames[0]["payload"]["fallback"] == "HOLD"
    assert frames[0]["payload"]["stage"] == "ORDERS"
    assert frames[0]["payload"]["warnings"] == [
        "FRANCE's MOVE order for the unit at 'PAR' used 'to' instead of 'destination'; "
        "treated as MOVE to 'XXX'."
    ]


def test_builds_turn_handler_degrade_frame_carries_unit_type_warning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """End-to-end for both fixes: a single-element-list unitType (``"unitType:": ["FLEET"]``)
    is recovered from the corrupted key, the rebuilt order still fails validation, and the
    degrade frame carries the recovery warning (previously dropped on degraded turns)."""
    bad_order = {"type": "BUILD", "location": "Edinburgh", "unitType:": ["FLEET"]}
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": _tool_use_stream("tool-1", "submit_orders", json.dumps({"orders": [bad_order]}))
    }
    _patch_boto3(
        harness_client,
        _lambda_partial_client(
            [
                {
                    "order": {"type": "BUILD", "unitType": "FLEET", "location": "Edinburgh"},
                    "error": _ERR_TERR,
                }
            ]
        ),
        monkeypatch,
    )
    monkeypatch.setenv("ENGINE_FUNCTION_NAME", "engine")
    monkeypatch.setattr(
        "agents.harness_bridge.builds._validate_builds_orders", Mock(return_value=_ERR_TERR)
    )
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.builds.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = builds_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "requiredCount": 0,
            "availableBuildLocations": [{"territory": "Edinburgh", "fleet": "Edinburgh"}],
            "gameState": {"map": "standard", "phase": "1901-WINTER-ADJUSTMENT"},
            "config": {"timing": {"orderRetryLimit": 0, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"power": "FRANCE", "orders": []}
    frames = write_frames_mock.call_args.args[1]
    assert frames[0]["type"] == "DEGRADED_EVENT"
    assert frames[0]["payload"]["reason"] == "ILLEGAL_ORDER"
    assert frames[0]["payload"]["fallback"] == "SKIP"
    assert frames[0]["payload"]["stage"] == "BUILDS"
    assert frames[0]["payload"]["warnings"] == [
        "FRANCE's BUILD order for 'Edinburgh' used 'unitType:' instead of 'unitType'; "
        "treated as BUILD FLEET."
    ]


def test_builds_turn_handler_skips_model_when_no_home_center_is_free(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness_client = Mock()
    _patch_boto3(harness_client, Mock(), monkeypatch)
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.builds.write_frames", write_frames_mock)

    result = builds_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/russia",
            "gameId": "game-123",
            "power": "RUSSIA",
            "requiredCount": 1,
            "availableBuildLocations": [],
            "gameState": {"map": "standard", "phase": "1904-WINTER-ADJUSTMENT"},
            "config": {"timing": {"orderRetryLimit": 2, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"power": "RUSSIA", "orders": []}
    harness_client.invoke_harness.assert_not_called()
    frames = write_frames_mock.call_args.args[1]
    assert len(frames) == 1
    assert frames[0]["type"] == "ORDER_SUBMITTED"
    assert frames[0]["payload"] == {
        "power": "RUSSIA",
        "orders": [],
        "blockedReason": "NO_FREE_HOME_CENTER",
        "requiredCount": 1,
    }


def test_retreats_turn_handler_salvages_valid_subset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    valid_order = {"type": "RETREAT", "location": "Burgundy", "destination": "Gascony"}
    invalid_order = {"type": "RETREAT", "location": "Burgundy", "destination": "Paris"}
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": _tool_use_stream(
            "tool-1",
            "submit_orders",
            json.dumps({"orders": [valid_order, invalid_order]}),
        )
    }
    _patch_boto3(
        harness_client,
        _lambda_partial_client(
            [
                {"order": valid_order, "error": None},
                {"order": invalid_order, "error": "'Paris' is not a legal retreat."},
            ]
        ),
        monkeypatch,
    )
    monkeypatch.setenv("ENGINE_FUNCTION_NAME", "engine")
    monkeypatch.setattr(
        "agents.harness_bridge.retreats._validate_retreat_orders",
        Mock(return_value="…"),
    )
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.retreats.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = retreats_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": "1901-FALL-RETREAT"},
            "config": {"timing": {"orderRetryLimit": 0, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {
        "power": "FRANCE",
        "orders": [valid_order],
        "rejected": [
            {
                "order": invalid_order,
                "reason": "'Paris' is not a legal retreat.",
                "attributedTo": "AGENT",
                "classification": "UNKNOWN",
                "outcome": "INVALID",
            }
        ],
    }
    frames = write_frames_mock.call_args.args[1]
    assert frames[0]["type"] == "DEGRADED_EVENT"
    assert frames[0]["payload"]["fallback"] == "SALVAGE"
    assert frames[0]["payload"]["stage"] == "RETREATS"
    assert frames[0]["payload"]["rejected"][0]["attributedTo"] == "AGENT"
    assert frames[0]["payload"]["rejected"][0]["outcome"] == "INVALID"


def test_builds_turn_handler_salvages_valid_subset_without_reask(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    valid_order = {"type": "BUILD", "unitType": "ARMY", "location": "PAR"}
    invalid_order = {"type": "BUILD", "unitType": "ARMY", "location": "XXX"}
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": _tool_use_stream(
            "tool-1", "submit_orders", json.dumps({"orders": [valid_order, invalid_order]})
        )
    }
    _patch_boto3(
        harness_client,
        _lambda_partial_client(
            [
                {"order": valid_order, "error": None},
                {"order": invalid_order, "error": "'XXX' is not a valid territory name."},
            ]
        ),
        monkeypatch,
    )
    monkeypatch.setenv("ENGINE_FUNCTION_NAME", "engine")
    monkeypatch.setattr(
        "agents.harness_bridge.builds._validate_builds_orders", Mock(return_value="…illegal…")
    )
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.builds.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = builds_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "requiredCount": 2,
            "availableBuildLocations": [{"territory": "PAR", "army": "PAR"}],
            "gameState": {"map": "standard", "phase": "1901-WINTER-ADJUSTMENT"},
            "config": {"timing": {"orderRetryLimit": 0, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {
        "power": "FRANCE",
        "orders": [valid_order],
        "rejected": [
            {
                "order": invalid_order,
                "reason": "'XXX' is not a valid territory name.",
                "attributedTo": "AGENT",
                "classification": "UNKNOWN",
                "outcome": "INVALID",
            }
        ],
    }
    frames = write_frames_mock.call_args.args[1]
    assert frames[0]["type"] == "DEGRADED_EVENT"
    assert frames[0]["payload"]["fallback"] == "SALVAGE"
    assert frames[0]["payload"]["stage"] == "BUILDS"
    assert frames[0]["payload"]["rejected"][0]["attributedTo"] == "AGENT"
    assert frames[0]["payload"]["rejected"][0]["outcome"] == "INVALID"
    # Two invokes: the (partially salvageable) loop attempt, then a confirmation to
    # resolve the pending submit_orders tool use with the salvage outcome. No forfeit
    # re-ask is needed because salvage succeeded.
    assert harness_client.invoke_harness.call_count == 2
    # The confirmation resolves the pending submit_orders tool use: it replays the
    # assistant toolUse turn and a user toolResult turn carrying the salvage outcome.
    confirm_msgs = harness_client.invoke_harness.call_args_list[1].kwargs["messages"]
    tool_result = confirm_msgs[1]["content"][0]["toolResult"]
    confirm_text = tool_result["content"][0]["text"]
    assert "salvaged" in confirm_text


def test_builds_reask_confirms_rebuilt_orders(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("agents.harness_bridge.validation._send_confirmation", Mock())
    # First sheet is all-illegal (salvage returns None) and requiredCount > 0, so the handler
    # makes one confirmation ask; the agent re-submits a legal build.
    harness_client = Mock()
    harness_client.invoke_harness.side_effect = [
        {
            "stream": _tool_use_stream(
                "tool-1",
                "submit_orders",
                json.dumps({"orders": [{"type": "BUILD", "unitType": "ARMY", "location": "XXX"}]}),
            )
        },
        {
            "stream": _tool_use_stream(
                "tool-2",
                "submit_orders",
                json.dumps({"orders": [{"type": "BUILD", "unitType": "ARMY", "location": "PAR"}]}),
            )
        },
        {"stream": _tool_use_stream("tool-3", "diary_entry", "{}")},
    ]
    _patch_boto3(
        harness_client,
        _lambda_partial_client([{"order": _BLD_XXX, "error": _ERR_TERR}]),
        monkeypatch,
    )
    monkeypatch.setenv("ENGINE_FUNCTION_NAME", "engine")
    monkeypatch.setattr(
        "agents.harness_bridge.builds._validate_builds_orders",
        Mock(side_effect=["…first sheet illegal…", None]),
    )
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.builds.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = builds_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "requiredCount": 1,
            "availableBuildLocations": [{"territory": "PAR", "army": "PAR"}],
            "gameState": {"map": "standard", "phase": "1901-WINTER-ADJUSTMENT"},
            "config": {"timing": {"orderRetryLimit": 0, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {
        "power": "FRANCE",
        "orders": [{"type": "BUILD", "unitType": "ARMY", "location": "PAR"}],
    }
    # Three invokes: the (rejected) loop attempt, the confirmation re-ask, and the success confirm.
    assert harness_client.invoke_harness.call_count == 3
    # The confirmation ask (second invoke) must carry the forfeit question.
    reask_msgs = harness_client.invoke_harness.call_args_list[1].kwargs["messages"]
    reask_text = reask_msgs[0]["content"][0]["text"]
    assert "Are you sure you want to forfeit" in reask_text
    # An ORDER_SUBMITTED frame was written for the confirmed rebuild.
    assert any(f["type"] == "ORDER_SUBMITTED" for f in write_frames_mock.call_args.args[1])


def test_builds_reask_confirmed_empty_forfeits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("agents.harness_bridge.validation._send_confirmation", Mock())
    # First sheet is all-illegal and requiredCount > 0, so the handler asks to confirm; the agent
    # confirms the forfeiture by submitting an empty list, which is a clean explicit forfeit.
    harness_client = Mock()
    harness_client.invoke_harness.side_effect = [
        {
            "stream": _tool_use_stream(
                "tool-1",
                "submit_orders",
                json.dumps({"orders": [{"type": "BUILD", "unitType": "ARMY", "location": "XXX"}]}),
            )
        },
        {"stream": _tool_use_stream("tool-2", "submit_orders", json.dumps({"orders": []}))},
        # Explicit-empty confirmation resolves its own tool use before the forfeit is recorded.
        {"stream": _tool_use_stream("tool-3", "diary_entry", "{}")},
    ]
    _patch_boto3(
        harness_client,
        _lambda_partial_client([{"order": _BLD_XXX, "error": _ERR_TERR}]),
        monkeypatch,
    )
    monkeypatch.setenv("ENGINE_FUNCTION_NAME", "engine")
    monkeypatch.setattr(
        "agents.harness_bridge.builds._validate_builds_orders",
        Mock(return_value="…first sheet illegal…"),
    )
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.builds.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = builds_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "requiredCount": 1,
            "availableBuildLocations": [{"territory": "PAR", "army": "PAR"}],
            "gameState": {"map": "standard", "phase": "1901-WINTER-ADJUSTMENT"},
            "config": {"timing": {"orderRetryLimit": 0, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"power": "FRANCE", "orders": []}
    assert harness_client.invoke_harness.call_count == 3
    reask_msgs = harness_client.invoke_harness.call_args_list[1].kwargs["messages"]
    reask_text = reask_msgs[0]["content"][0]["text"]
    assert "Are you sure you want to forfeit" in reask_text
    frames = write_frames_mock.call_args.args[1]
    assert [f["type"] for f in frames] == ["ORDER_SUBMITTED"]
    assert frames[0]["payload"]["orders"] == []


def test_builds_reask_frame_keeps_the_recovery_warnings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("agents.harness_bridge.validation._send_confirmation", Mock())
    harness_client = Mock()
    harness_client.invoke_harness.side_effect = [
        {
            "stream": _tool_use_stream(
                "tool-1",
                "submit_orders",
                json.dumps({"orders": [{"type": "BUILD", "unitType": "ARMY", "location": "XXX"}]}),
            )
        },
        {
            "stream": _tool_use_stream(
                "tool-2",
                "submit_orders",
                json.dumps({"orders": [{"unitType": "ARMY", "location": "PAR"}]}),
            )
        },
        {"stream": _tool_use_stream("tool-3", "diary_entry", "{}")},
    ]
    _patch_boto3(
        harness_client,
        _lambda_partial_client([{"order": _BLD_XXX, "error": _ERR_TERR}]),
        monkeypatch,
    )
    monkeypatch.setenv("ENGINE_FUNCTION_NAME", "engine")
    monkeypatch.setattr(
        "agents.harness_bridge.builds._validate_builds_orders",
        Mock(side_effect=["…first sheet illegal…", None]),
    )
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.builds.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    builds_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "requiredCount": 1,
            "availableBuildLocations": [{"territory": "PAR", "army": "PAR"}],
            "gameState": {"map": "standard", "phase": "1901-WINTER-ADJUSTMENT"},
            "config": {"timing": {"orderRetryLimit": 0, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    (frame,) = write_frames_mock.call_args.args[1]
    assert frame["type"] == "ORDER_SUBMITTED"
    assert frame["payload"]["warnings"] == [
        "FRANCE's order for 'PAR' was missing 'type'; treated as BUILD."
    ]


def test_builds_reask_illegal_resubmission_degrades_with_its_own_detail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("agents.harness_bridge.validation._send_confirmation", Mock())
    # Issue #53 follow-up: the confirmation re-ask resubmits a DIFFERENT illegal build than the
    # one that prompted it. The final DEGRADED_EVENT must carry the re-ask's own detail, not the
    # stale detail/warnings from the pre-confirmation attempt.
    harness_client = Mock()
    harness_client.invoke_harness.side_effect = [
        {
            "stream": _tool_use_stream(
                "tool-1",
                "submit_orders",
                json.dumps({"orders": [{"type": "BUILD", "unitType": "ARMY", "location": "XXX"}]}),
            )
        },
        {
            "stream": _tool_use_stream(
                "tool-2",
                "submit_orders",
                json.dumps({"orders": [{"type": "BUILD", "unitType": "FLEET", "location": "YYY"}]}),
            )
        },
    ]
    _patch_boto3(
        harness_client,
        _lambda_partial_client(
            [
                {"order": _BLD_XXX, "error": _ERR_TERR},
                {
                    "order": {"type": "BUILD", "unitType": "FLEET", "location": "YYY"},
                    "error": "FLEET must be built at a coastal location.",
                },
            ]
        ),
        monkeypatch,
    )
    monkeypatch.setenv("ENGINE_FUNCTION_NAME", "engine")
    monkeypatch.setattr(
        "agents.harness_bridge.builds._validate_builds_orders",
        Mock(side_effect=["…first sheet illegal…", "…re-ask sheet also illegal…"]),
    )
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.builds.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = builds_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "requiredCount": 1,
            "availableBuildLocations": [{"territory": "PAR", "army": "PAR"}],
            "gameState": {"map": "standard", "phase": "1901-WINTER-ADJUSTMENT"},
            "config": {"timing": {"orderRetryLimit": 0, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"power": "FRANCE", "orders": []}
    frames = write_frames_mock.call_args.args[1]
    assert frames[0]["type"] == "DEGRADED_EVENT"
    assert frames[0]["payload"]["reason"] == "ILLEGAL_ORDER"
    assert frames[0]["payload"]["detail"] == "…re-ask sheet also illegal…"


def test_builds_reask_best_effort_on_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("agents.harness_bridge.validation._send_confirmation", Mock())
    # First sheet is all-illegal and requiredCount > 0, so the handler asks to confirm; that ask
    # times out, so the turn degrades cleanly instead of crashing.
    harness_client = Mock()
    harness_client.invoke_harness.side_effect = [
        {
            "stream": _tool_use_stream(
                "tool-1",
                "submit_orders",
                json.dumps({"orders": [{"type": "BUILD", "unitType": "ARMY", "location": "XXX"}]}),
            )
        },
        ReadTimeoutError(endpoint_url="https://example.test"),
    ]
    _patch_boto3(
        harness_client,
        _lambda_partial_client([{"order": _BLD_XXX, "error": _ERR_TERR}]),
        monkeypatch,
    )
    monkeypatch.setenv("ENGINE_FUNCTION_NAME", "engine")
    monkeypatch.setattr(
        "agents.harness_bridge.builds._validate_builds_orders",
        Mock(return_value="…first sheet illegal…"),
    )
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.builds.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = builds_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "requiredCount": 1,
            "availableBuildLocations": [{"territory": "PAR", "army": "PAR"}],
            "gameState": {"map": "standard", "phase": "1901-WINTER-ADJUSTMENT"},
            "config": {"timing": {"orderRetryLimit": 0, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"power": "FRANCE", "orders": []}
    assert harness_client.invoke_harness.call_count == 2
    frames = write_frames_mock.call_args.args[1]
    assert frames[0]["type"] == "DEGRADED_EVENT"
    assert frames[0]["payload"]["reason"] == "ILLEGAL_ORDER"
    assert frames[0]["payload"]["stage"] == "BUILDS"


def test_builds_no_reask_when_required_count_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("agents.harness_bridge.validation._send_confirmation", Mock())
    # requiredCount is 0 (a disband phase), so even an all-illegal sheet must degrade straight
    # away without a confirmation re-ask.
    harness_client = Mock()
    harness_client.invoke_harness.return_value = {
        "stream": _tool_use_stream(
            "tool-1",
            "submit_orders",
            json.dumps({"orders": [{"type": "DISBAND", "location": "XXX"}]}),
        )
    }
    _patch_boto3(
        harness_client,
        _lambda_partial_client([{"order": _DIS_XXX, "error": _ERR_TERR}]),
        monkeypatch,
    )
    monkeypatch.setenv("ENGINE_FUNCTION_NAME", "engine")
    monkeypatch.setattr(
        "agents.harness_bridge.builds._validate_builds_orders", Mock(return_value="…illegal…")
    )
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.builds.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = builds_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "requiredCount": 0,
            "availableBuildLocations": [],
            "gameState": {"map": "standard", "phase": "1901-WINTER-ADJUSTMENT"},
            "config": {"timing": {"orderRetryLimit": 0, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"power": "FRANCE", "orders": []}
    # No confirmation re-ask: exactly one harness invoke.
    assert harness_client.invoke_harness.call_count == 1
    frames = write_frames_mock.call_args.args[1]
    assert frames[0]["type"] == "DEGRADED_EVENT"
    assert frames[0]["payload"]["reason"] == "ILLEGAL_ORDER"
    assert frames[0]["payload"]["stage"] == "BUILDS"


def test_builds_empty_sheet_triggers_reask_and_rebuilds(monkeypatch: pytest.MonkeyPatch) -> None:
    # Issue #33: a *legal but empty* build sheet silently forfeits the quota. When requiredCount
    # > 0 the handler must make one confirmation ask first; the agent re-submits a legal build.
    harness_client = Mock()
    harness_client.invoke_harness.side_effect = [
        # Attempt 1: an empty (valid) build sheet.
        {"stream": _tool_use_stream("tool-1", "submit_orders", json.dumps({"orders": []}))},
        # Confirmation re-ask: the agent re-submits a legal build.
        {
            "stream": _tool_use_stream(
                "tool-2",
                "submit_orders",
                json.dumps({"orders": [{"type": "BUILD", "unitType": "ARMY", "location": "PAR"}]}),
            )
        },
        # Confirmation that the rebuilt sheet was accepted (resolves the tool use).
        {"stream": _tool_use_stream("tool-3", "diary_entry", "{}")},
    ]
    _patch_boto3(
        harness_client,
        _lambda_partial_client([{"order": _BLD_XXX, "error": _ERR_TERR}]),
        monkeypatch,
    )
    monkeypatch.setenv("ENGINE_FUNCTION_NAME", "engine")
    monkeypatch.setattr(
        "agents.harness_bridge.builds._validate_builds_orders",
        Mock(side_effect=[None, None]),
    )
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.builds.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = builds_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "requiredCount": 1,
            "availableBuildLocations": [{"territory": "PAR", "army": "PAR"}],
            "gameState": {"map": "standard", "phase": "1901-WINTER-ADJUSTMENT"},
            "config": {"timing": {"orderRetryLimit": 0, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {
        "power": "FRANCE",
        "orders": [{"type": "BUILD", "unitType": "ARMY", "location": "PAR"}],
    }
    # Three invokes: the empty-sheet attempt, the confirmation re-ask (which rebuilds),
    # and the success confirmation.
    assert harness_client.invoke_harness.call_count == 3
    reask_msgs = harness_client.invoke_harness.call_args_list[1].kwargs["messages"]
    reask_text = reask_msgs[0]["content"][0]["text"]
    assert "Are you sure you want to forfeit" in reask_text
    assert any(f["type"] == "ORDER_SUBMITTED" for f in write_frames_mock.call_args.args[1])


def test_builds_empty_sheet_reask_failure_degrades_instead_of_silent_forfeit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Issue #33 (review follow-up): when the ORIGINAL sheet was already empty, a re-ask that
    # itself fails (here: times out) is not an explicit confirmation. The handler must degrade
    # with a DEGRADED_EVENT rather than silently accepting the empty sheet as ORDER_SUBMITTED.
    harness_client = Mock()
    harness_client.invoke_harness.side_effect = [
        {"stream": _tool_use_stream("tool-1", "submit_orders", json.dumps({"orders": []}))},
        ReadTimeoutError(endpoint_url="https://example.test"),
    ]
    _patch_boto3(
        harness_client,
        _lambda_partial_client([{"order": _BLD_XXX, "error": _ERR_TERR}]),
        monkeypatch,
    )
    monkeypatch.setenv("ENGINE_FUNCTION_NAME", "engine")
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.builds.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = builds_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "requiredCount": 1,
            "availableBuildLocations": [{"territory": "PAR", "army": "PAR"}],
            "gameState": {"map": "standard", "phase": "1901-WINTER-ADJUSTMENT"},
            "config": {"timing": {"orderRetryLimit": 0, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"power": "FRANCE", "orders": []}
    assert harness_client.invoke_harness.call_count == 2
    assert not any(f["type"] == "ORDER_SUBMITTED" for f in write_frames_mock.call_args.args[1])
    frames = write_frames_mock.call_args.args[1]
    assert frames[0]["type"] == "DEGRADED_EVENT"
    assert frames[0]["payload"]["stage"] == "BUILDS"


def test_builds_empty_sheet_reask_confirms_forfeit_without_stale_confirmation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Issue #53: the original sheet is already legal-and-empty, so the confirmation re-ask fires
    # from the main loop's `if not orders:` branch (not the final-illegal-attempt salvage path).
    # The agent confirms the forfeiture by re-submitting an empty list; `_confirm_build_forfeiture`
    # already resolves that re-ask's own tool use, so the handler must NOT send a second, stale
    # confirmation replaying the original (superseded) tool_calls.
    harness_client = Mock()
    harness_client.invoke_harness.side_effect = [
        {"stream": _tool_use_stream("tool-1", "submit_orders", json.dumps({"orders": []}))},
        # Confirmation re-ask: the agent confirms the forfeiture with another empty list.
        {"stream": _tool_use_stream("tool-2", "submit_orders", json.dumps({"orders": []}))},
        # Resolves that re-ask's own tool use (fire-and-forget from `_send_confirmation`).
        {"stream": _tool_use_stream("tool-3", "diary_entry", "{}")},
    ]
    _patch_boto3(
        harness_client,
        _lambda_partial_client([{"order": _BLD_XXX, "error": _ERR_TERR}]),
        monkeypatch,
    )
    monkeypatch.setenv("ENGINE_FUNCTION_NAME", "engine")
    monkeypatch.setattr(
        "agents.harness_bridge.builds._validate_builds_orders", Mock(return_value=None)
    )
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.builds.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = builds_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "requiredCount": 1,
            "availableBuildLocations": [{"territory": "PAR", "army": "PAR"}],
            "gameState": {"map": "standard", "phase": "1901-WINTER-ADJUSTMENT"},
            "config": {"timing": {"orderRetryLimit": 0, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"power": "FRANCE", "orders": []}
    # Three invokes: the empty-sheet attempt, the confirmation re-ask, and that re-ask's own
    # confirmation (resolved inline by `_confirm_build_forfeiture`) - no fourth, stale
    # confirmation replaying the original (superseded) tool_calls.
    assert harness_client.invoke_harness.call_count == 3
    last_msgs = harness_client.invoke_harness.call_args_list[2].kwargs["messages"]
    tool_result_text = last_msgs[1]["content"][0]["toolResult"]["content"][0]["text"]
    assert tool_result_text == "Forfeiture confirmed; no builds submitted."
    assert any(f["type"] == "ORDER_SUBMITTED" for f in write_frames_mock.call_args.args[1])


def test_builds_final_timeout_triggers_reask(monkeypatch: pytest.MonkeyPatch) -> None:
    # Issue #33: a timeout on the final attempt forfeits the build quota. When requiredCount > 0
    # the handler must still make one confirmation ask before degrading.
    harness_client = Mock()
    harness_client.invoke_harness.side_effect = [
        ReadTimeoutError(endpoint_url="https://example.test"),
        # The confirmation ask also times out, so the forfeit proceeds and the turn degrades.
        ReadTimeoutError(endpoint_url="https://example.test"),
    ]
    _patch_boto3(
        harness_client,
        _lambda_partial_client([{"order": _BLD_XXX, "error": _ERR_TERR}]),
        monkeypatch,
    )
    monkeypatch.setenv("ENGINE_FUNCTION_NAME", "engine")
    monkeypatch.setattr(
        "agents.harness_bridge.builds._validate_builds_orders", Mock(return_value=None)
    )
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.builds.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = builds_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "requiredCount": 1,
            "availableBuildLocations": [{"territory": "PAR", "army": "PAR"}],
            "gameState": {"map": "standard", "phase": "1901-WINTER-ADJUSTMENT"},
            "config": {"timing": {"orderRetryLimit": 0, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {"power": "FRANCE", "orders": []}
    # Two invokes: the timed-out attempt, then the (timed-out) confirmation ask.
    assert harness_client.invoke_harness.call_count == 2
    reask_msgs = harness_client.invoke_harness.call_args_list[1].kwargs["messages"]
    reask_text = reask_msgs[0]["content"][0]["text"]
    assert "Are you sure you want to forfeit" in reask_text
    frames = write_frames_mock.call_args.args[1]
    assert frames[0]["type"] == "DEGRADED_EVENT"
    assert frames[0]["payload"]["reason"] == "TIMEOUT"
    assert frames[0]["payload"]["stage"] == "BUILDS"


def test_builds_final_no_tool_triggers_reask(monkeypatch: pytest.MonkeyPatch) -> None:
    # Issue #33: a final attempt that never calls submit_orders forfeits the quota. When
    # requiredCount > 0 the handler must still make one confirmation ask before degrading.
    harness_client = Mock()
    harness_client.invoke_harness.side_effect = [
        # Attempt 1: a tool call that is NOT submit_orders (so submit_orders_call is None).
        {"stream": _tool_use_stream("tool-1", "diary_entry", "{}")},
        # The confirmation ask re-submits a legal build.
        {
            "stream": _tool_use_stream(
                "tool-2",
                "submit_orders",
                json.dumps({"orders": [{"type": "BUILD", "unitType": "ARMY", "location": "PAR"}]}),
            )
        },
        # Confirmation that the rebuilt sheet was accepted (resolves the tool use).
        {"stream": _tool_use_stream("tool-3", "diary_entry", "{}")},
    ]
    _patch_boto3(
        harness_client,
        _lambda_partial_client([{"order": _BLD_XXX, "error": _ERR_TERR}]),
        monkeypatch,
    )
    monkeypatch.setenv("ENGINE_FUNCTION_NAME", "engine")
    monkeypatch.setattr(
        "agents.harness_bridge.builds._validate_builds_orders",
        Mock(side_effect=[None, None]),
    )
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.builds.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.validation.write_frames", write_frames_mock)
    monkeypatch.setattr("agents.harness_bridge.degrade.write_frames", write_frames_mock)

    result = builds_turn_handler(
        {
            "harnessArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:harness/france",
            "gameId": "game-123",
            "power": "FRANCE",
            "requiredCount": 1,
            "availableBuildLocations": [{"territory": "PAR", "army": "PAR"}],
            "gameState": {"map": "standard", "phase": "1901-WINTER-ADJUSTMENT"},
            "config": {"timing": {"orderRetryLimit": 0, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert result == {
        "power": "FRANCE",
        "orders": [{"type": "BUILD", "unitType": "ARMY", "location": "PAR"}],
    }
    # Three invokes: the no-submit_orders attempt, the confirmation re-ask (which rebuilds),
    # and the success confirmation.
    assert harness_client.invoke_harness.call_count == 3
    reask_msgs = harness_client.invoke_harness.call_args_list[1].kwargs["messages"]
    reask_text = reask_msgs[0]["content"][0]["text"]
    assert "Are you sure you want to forfeit" in reask_text
    assert any(f["type"] == "ORDER_SUBMITTED" for f in write_frames_mock.call_args.args[1])


def test_orders_frame_reports_failed_model_calls_across_retries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime_call = Mock(
        side_effect=[
            RuntimeInvocation(
                tool_calls=[{"id": "tool-1", "name": "end_negotiation", "input": {}}],
                text_output="",
                model_invocations=[RuntimeModelInvocation("call-1", "model-1", 100, 20, 0, 0, 1)],
                failed_model_calls=1,
            ),
            RuntimeInvocation(
                tool_calls=[
                    {
                        "id": "tool-2",
                        "name": "submit_orders",
                        "input": {"orders": [{"type": "HOLD", "location": "PAR"}]},
                    }
                ],
                text_output="",
                model_invocations=[RuntimeModelInvocation("call-2", "model-1", 50, 10, 0, 0, 1)],
                failed_model_calls=2,
            ),
            RuntimeInvocation(
                tool_calls=[], text_output="", model_invocations=[], failed_model_calls=0
            ),
        ]
    )
    monkeypatch.setattr("agents.harness_bridge.client.invoke_runtime_once", runtime_call)
    monkeypatch.setattr("agents.harness_bridge.orders._validate_orders", Mock(return_value=None))
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.orders.write_frames", write_frames_mock)

    orders_turn_handler(
        {
            "runtimeArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:runtime/france",
            "harnessArn": "unused",
            "gameId": "game-123",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"orderRetryLimit": 2, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    payload = write_frames_mock.call_args.args[1][0]["payload"]
    assert payload["tokenUsage"]["modelCallCount"] == 2
    assert payload["tokenUsage"]["failedCallCount"] == 3
    assert payload["tokenUsage"]["modelId"] == "model-1"


def test_runtime_response_without_failed_calls_leaves_frame_unmeasured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime_call = Mock(
        return_value=RuntimeInvocation(
            tool_calls=[
                {
                    "id": "tool-1",
                    "name": "submit_orders",
                    "input": {"orders": [{"type": "HOLD", "location": "PAR"}]},
                }
            ],
            text_output="",
            model_invocations=[RuntimeModelInvocation("call-1", "model-1", 50, 10, 0, 0, 1)],
        )
    )
    monkeypatch.setattr("agents.harness_bridge.client.invoke_runtime_once", runtime_call)
    monkeypatch.setattr("agents.harness_bridge.orders._validate_orders", Mock(return_value=None))
    write_frames_mock = Mock()
    monkeypatch.setattr("agents.harness_bridge.orders.write_frames", write_frames_mock)

    orders_turn_handler(
        {
            "runtimeArn": "arn:aws:bedrock-agentcore:eu-central-1:111111111111:runtime/france",
            "harnessArn": "unused",
            "gameId": "game-123",
            "power": "FRANCE",
            "gameState": {"map": "standard", "phase": "1901-SPRING-MOVEMENT"},
            "config": {"timing": {"orderRetryLimit": 2, "modelCallTimeoutSeconds": 90}},
        },
        None,
    )

    assert "failedCallCount" not in write_frames_mock.call_args.args[1][0]["payload"]["tokenUsage"]


@pytest.mark.parametrize(
    ("stop_reason", "error", "failed_calls"),
    [
        # The throttled call is retried in-process: 1 call + 4 retries, 2 failed calls each.
        ("model_unavailable", BedrockThrottlingError, 10),
        ("deadline_exceeded", ModelDeadlineError, 10),
        ("agent_busy", AgentBusyError, 2),
        ("max_tokens", AgentMalformedOutputError, 2),
    ],
)
def test_failed_runtime_calls_are_recorded_before_the_call_raises(
    monkeypatch: pytest.MonkeyPatch, stop_reason: str, error: type[Exception], failed_calls: int
) -> None:
    from agents.harness_bridge.client import _invoke_once
    from agents.harness_bridge.token_usage import ModelInvocationLog

    monkeypatch.setattr(
        "agents.harness_bridge.client.invoke_runtime_once",
        Mock(
            return_value=RuntimeInvocation(
                [], "", [], stop_reason=stop_reason, failed_model_calls=2
            )
        ),
    )
    log = ModelInvocationLog()

    with pytest.raises(error):
        _invoke_once(
            harness_arn="arn:aws:bedrock-agentcore:eu-central-1:111111111111:runtime/x",
            game_id="game-123",
            power="FRANCE",
            model_id="requested-model",
            messages=[],
            model_invocations=log,
        )

    assert log.failed_calls == failed_calls
    assert log.model_id == "requested-model"


def test_a_runtime_deadline_is_reported_with_the_call_limit_not_as_throttling(
    monkeypatch: pytest.MonkeyPatch, throttling_sleep: Mock
) -> None:
    from agents.harness_bridge.client import _invoke_once

    runtime_call = Mock(return_value=RuntimeInvocation([], "", [], stop_reason="deadline_exceeded"))
    monkeypatch.setattr("agents.harness_bridge.client.invoke_runtime_once", runtime_call)

    with pytest.raises(ModelDeadlineError, match="did not answer within the 15s call limit"):
        _invoke_once(
            harness_arn="arn:aws:bedrock-agentcore:eu-central-1:111111111111:runtime/x",
            game_id="game-123",
            power="FRANCE",
            model_id=None,
            messages=[],
            timeout_s=15,
        )

    assert runtime_call.call_count == 5


def test_a_confirmation_call_is_never_retried_on_throttling(
    monkeypatch: pytest.MonkeyPatch, throttling_sleep: Mock
) -> None:
    from agents.harness_bridge.client import _invoke_once

    runtime_call = Mock(return_value=RuntimeInvocation([], "", [], stop_reason="model_unavailable"))
    monkeypatch.setattr("agents.harness_bridge.client.invoke_runtime_once", runtime_call)

    with pytest.raises(BedrockThrottlingError):
        _invoke_once(
            harness_arn="arn:aws:bedrock-agentcore:eu-central-1:111111111111:runtime/x",
            game_id="game-123",
            power="FRANCE",
            model_id=None,
            messages=[],
            stage="CONFIRMATION",
        )

    assert runtime_call.call_count == 1
    throttling_sleep.assert_not_called()


def test_salvage_with_nothing_legal_closes_the_final_tool_call_with_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agents.harness_bridge import validation

    send = Mock()
    monkeypatch.setattr(validation, "_send_confirmation", send)
    monkeypatch.setattr(
        validation,
        "_validate_partial",
        Mock(return_value=[{"order": {"type": "HOLD"}, "error": "Illegal", "classification": "X"}]),
    )

    salvaged, rejected = validation._salvage_valid_orders(
        "game-123",
        "FRANCE",
        "1901-SPRING-MOVEMENT",
        "ORDERS",
        [{"type": "HOLD"}],
        "orders",
        {},
        harness_arn="arn",
        model_id=None,
        timeout_s=90,
        tool_calls=[{"id": "tool-1", "name": "submit_orders", "input": {}}],
        submit_orders_tool_id="tool-1",
        error_detail="Location not found.",
    )

    assert salvaged is None
    assert len(rejected) == 1
    result = send.call_args.kwargs["tool_results"][0]
    assert result["status"] == "error"
    assert "Location not found." in result["content"][0]["text"]
    assert "rejected" in result["content"][0]["text"]
