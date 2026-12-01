"""Invoke an AgentCore Harness and collect its structured tool-use response.

This package is a structural split of the original single-file ``harness_bridge`` module (see
the CDK handler strings in ``cdk/lib/orchestration-stack.ts``, e.g.
``agents.harness_bridge.orders_turn_handler``, which resolve unchanged against this package).
Every public name below is re-exported for backwards compatibility, and ``boto3`` is imported
here (rather than only in ``.client``) so tests that monkeypatch
``agents.harness_bridge.boto3.client`` keep working unchanged.
"""

from typing import Any

import boto3  # noqa: F401  (re-exported for `monkeypatch.setattr("agents.harness_bridge.boto3...")`)

from ._common import (
    _MAX_DIARY_NARRATOR_RETRY_ATTEMPTS,
    _additional_instructions,
    _memory_window_years,
)
from .builds import _builds_turn_handler
from .client import _agentcore_client, _invoke_once
from .context import _render_turn_context
from .degrade import (
    _safety_net,
    _write_builds_degraded,
    _write_diary_degraded,
    _write_narrator_degraded,
    _write_negotiation_degraded,
    _write_orders_degraded,
    _write_retreats_degraded,
)
from .diary import _diary_turn_handler
from .narrator import _narrator_turn_handler
from .negotiation import _negotiation_turn_handler
from .orders import _orders_turn_handler
from .recovery import _recover_build_unit_type
from .retreats import _retreats_turn_handler

__all__ = [
    "lambda_handler",
    "negotiation_turn_handler",
    "orders_turn_handler",
    "retreats_turn_handler",
    "builds_turn_handler",
    "narrator_turn_handler",
    "diary_turn_handler",
    "_MAX_DIARY_NARRATOR_RETRY_ATTEMPTS",
    "_render_turn_context",
    "_agentcore_client",
    "_recover_build_unit_type",
]


def lambda_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """Run one Harness turn with private per-game, per-power memory identity."""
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
    submit_orders = next((call for call in tool_calls if call["name"] == "submit_orders"), None)
    diary_entry = next((call for call in tool_calls if call["name"] == "diary_entry"), None)
    narrate = next((call for call in tool_calls if call["name"] == "narrate"), None)
    result: dict[str, Any] = {"toolCalls": tool_calls}
    if submit_orders is not None:
        result["submitOrders"] = submit_orders
    if diary_entry is not None:
        result["diaryEntry"] = diary_entry
    if narrate is not None:
        result["narration"] = narrate
    return result


# Public Lambda entry points (referenced by name in cdk/lib/orchestration-stack.ts). Each is the
# underscore-prefixed core above wrapped in the safety net, so an unexpected error degrades the
# turn instead of 500-ing and being mislabelled TIMEOUT by the Step Functions States.ALL catch.
negotiation_turn_handler = _safety_net(
    _negotiation_turn_handler,
    _write_negotiation_degraded,
    degrade_extras=lambda event: {"round_number": event.get("round", 1)},
)
orders_turn_handler = _safety_net(_orders_turn_handler, _write_orders_degraded)
retreats_turn_handler = _safety_net(_retreats_turn_handler, _write_retreats_degraded)
builds_turn_handler = _safety_net(
    _builds_turn_handler,
    _write_builds_degraded,
    degrade_extras=lambda event: {"required_count": event.get("requiredCount")},
)
# narrator_turn_handler has no `power` and its degrade helper takes previousSummary instead.
narrator_turn_handler = _safety_net(
    _narrator_turn_handler, _write_narrator_degraded, requires_power=False
)
diary_turn_handler = _safety_net(_diary_turn_handler, _write_diary_degraded)
