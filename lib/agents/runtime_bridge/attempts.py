"""Persist observed attempts independently of turn success and usage accounting."""

import json
import logging
import uuid
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import wraps
from typing import Any

from orchestration.frame_writer import write_frames

from .client import RuntimeModelAttempt

_logger = logging.getLogger(__name__)


@dataclass
class _Request:
    game_id: str
    power: str
    phase: str
    stage: str
    request_id: str
    seen: set[str] = field(default_factory=set)
    retry_reason: str | None = None
    invocation_reason: str | None = None


_request: ContextVar[_Request | None] = ContextVar("model_request", default=None)
_Handler = Callable[[dict[str, Any], Any], dict[str, Any]]


def with_model_request_context(stage: str) -> Callable[[_Handler], _Handler]:
    """Scope a logical identity to a handler, never to a Lambda/SFN retry attempt."""

    def decorate(handler: _Handler) -> _Handler:
        @wraps(handler)
        def wrapper(event: dict[str, Any], context: Any) -> dict[str, Any]:
            request = None
            try:
                game_id = event.get("gameId", "")
                power = event.get("power", "NARRATOR")
                phase = event.get("gameState", {}).get("phase", "")
                identity: list[Any] = [game_id, power, phase, stage]
                if stage == "NEGOTIATION":
                    identity.append(event.get("round", 1))
                request_id = str(uuid.uuid5(uuid.NAMESPACE_URL, json.dumps(identity)))
                request = _Request(game_id, power, phase, stage, request_id)
            except Exception as error:
                _logger.warning(
                    "Model attempt context unavailable %s",
                    json.dumps({"stage": stage, "error": repr(error)}),
                )
            token = _request.set(request)
            try:
                return handler(event, context)
            finally:
                _request.reset(token)

        return wrapper

    return decorate


def logical_request_id() -> str | None:
    context = _request.get()
    return context.request_id if context is not None else None


def record_retry_reason(reason: str) -> None:
    context = _request.get()
    if context is not None:
        context.retry_reason = reason


def invocation_retry_reason() -> str | None:
    context = _request.get()
    if context is None:
        return None
    context.invocation_reason = context.retry_reason
    context.retry_reason = None
    return context.invocation_reason


def persist_model_attempts(attempts: list[RuntimeModelAttempt]) -> None:
    """Write only explicit attempts; usage metadata is deliberately not a fallback."""
    context = _request.get()
    if context is None:
        return
    frames = []
    new_ids = set()
    for index, attempt in enumerate(attempts):
        if attempt.invocation_id in context.seen or attempt.invocation_id in new_ids:
            continue
        new_ids.add(attempt.invocation_id)
        reason = attempt.retry_reason
        if reason is None and index == 0:
            reason = context.invocation_reason
        frames.append(
            {
                "type": "MODEL_ATTEMPT",
                "phase": context.phase,
                "timestamp": datetime.now(UTC).isoformat(),
                "payload": {
                    "requestId": context.request_id,
                    "invocationId": attempt.invocation_id,
                    "modelId": attempt.model_id,
                    "power": context.power,
                    "stage": context.stage,
                    **({"retryReason": reason} if reason is not None else {}),
                },
            }
        )
    if frames:
        try:
            write_frames(context.game_id, frames)
        except Exception as error:
            _logger.warning(
                "Model attempt telemetry persistence failed %s",
                json.dumps(
                    {
                        "gameId": context.game_id,
                        "power": context.power,
                        "phase": context.phase,
                        "stage": context.stage,
                        "requestId": context.request_id,
                        "invocationIds": sorted(new_ids),
                        "error": repr(error),
                    }
                ),
            )
            return
    context.seen.update(new_ids)
