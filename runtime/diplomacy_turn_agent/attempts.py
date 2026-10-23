"""Observe model stream invocations, independently of response/usage metadata."""

import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

_attempts: ContextVar[list[dict[str, str]] | None] = ContextVar("model_attempts", default=None)


@contextmanager
def collect_model_attempts(attempts: list[dict[str, str]]) -> Iterator[None]:
    token = _attempts.set(attempts)
    try:
        yield
    finally:
        _attempts.reset(token)


@contextmanager
def exclude_model_attempts() -> Iterator[None]:
    """Exclude auxiliary summary calls without changing their model execution."""
    token = _attempts.set(None)
    try:
        yield
    finally:
        _attempts.reset(token)


def observe_model(model: Any, model_id: str) -> Any:
    """Count each actual stream entry, including retries that produce no metadata.

    SDK retries inside a single stream and calls whose Runtime response is lost are
    not observable here. This observer neither retries nor changes model behavior.
    """
    stream = model.stream

    async def observed_stream(*args: Any, **kwargs: Any) -> AsyncIterator[Any]:
        attempts = _attempts.get()
        if attempts is not None:
            attempts.append({"invocationId": str(uuid.uuid4()), "modelId": model_id})
        async for event in stream(*args, **kwargs):
            yield event

    model.stream = observed_stream
    return model
