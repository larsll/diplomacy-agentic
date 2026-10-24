"""Count model stream entries so failed calls (no usage metadata) are still observable."""

from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any


@dataclass
class ModelCallCounter:
    started: int = 0

    def failed(self, completed: int) -> int:
        """Calls that never produced usage metadata, e.g. timeouts and provider errors."""
        return max(0, self.started - completed)


_counter: ContextVar[ModelCallCounter | None] = ContextVar("model_call_counter", default=None)


@contextmanager
def count_model_calls(counter: ModelCallCounter) -> Iterator[None]:
    token = _counter.set(counter)
    try:
        yield
    finally:
        _counter.reset(token)


@contextmanager
def exclude_model_calls() -> Iterator[None]:
    """Keep auxiliary calls (automatic context summaries) out of the turn's call count."""
    token = _counter.set(None)
    try:
        yield
    finally:
        _counter.reset(token)


def observe_model(model: Any) -> Any:
    """Count each entry into the model stream without altering retries or behavior.

    Retries performed inside one provider SDK stream are not visible here.
    """
    stream = model.stream

    async def counted_stream(*args: Any, **kwargs: Any) -> AsyncIterator[Any]:
        counter = _counter.get()
        if counter is not None:
            counter.started += 1
        async for event in stream(*args, **kwargs):
            yield event

    model.stream = counted_stream
    return model
