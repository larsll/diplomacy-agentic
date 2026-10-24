"""Observe model stream invocations, independently of response/usage metadata."""

import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

import openai
from botocore.exceptions import (
    ClientError,
    ConnectionClosedError,
    ConnectTimeoutError,
    EndpointConnectionError,
    HTTPClientError,
    ReadTimeoutError,
)
from strands.types.exceptions import ContextWindowOverflowException, ModelThrottledException

_attempts: ContextVar[list[dict[str, str]] | None] = ContextVar("model_attempts", default=None)


@dataclass
class _Retry:
    reason: str | None = None


_retry: ContextVar[_Retry | None] = ContextVar("model_retry", default=None)


@contextmanager
def collect_model_attempts(
    attempts: list[dict[str, str]], retry_reason: str | None = None
) -> Iterator[None]:
    token = _attempts.set(attempts)
    retry_token = _retry.set(_Retry(retry_reason))
    try:
        yield
    finally:
        _attempts.reset(token)
        _retry.reset(retry_token)


@contextmanager
def exclude_model_attempts() -> Iterator[None]:
    """Exclude auxiliary summary calls without changing their model execution."""
    token = _attempts.set(None)
    try:
        yield
    finally:
        _attempts.reset(token)


def failure_category(error: Exception) -> str:
    """Classify typed failures only; unknown provider prose is not a reason code."""
    if isinstance(error, ContextWindowOverflowException):
        return "CONTENT"
    if isinstance(
        error,
        ModelThrottledException
        | TimeoutError
        | ConnectionError
        | ConnectionClosedError
        | ConnectTimeoutError
        | EndpointConnectionError
        | HTTPClientError
        | ReadTimeoutError
        | openai.RateLimitError
        | openai.InternalServerError
        | openai.APIConnectionError,
    ):
        return "TECHNICAL"
    if isinstance(error, ClientError):
        code = str(error.response.get("Error", {}).get("Code", "")).lower()
        if code in {
            "throttlingexception",
            "toomanyrequestsexception",
            "serviceunavailableexception",
            "modelnotreadyexception",
            "internalserverexception",
            "modeltimeoutexception",
            "timeoutexception",
            "requesttimeoutexception",
        }:
            return "TECHNICAL"
    return "UNKNOWN"


def observe_model(model: Any, model_id: str) -> Any:
    """Count each actual stream entry, including retries that produce no metadata.

    SDK retries inside a single stream and calls whose Runtime response is lost are
    not observable here. This observer neither retries nor changes model behavior.
    """
    stream = model.stream

    async def observed_stream(*args: Any, **kwargs: Any) -> AsyncIterator[Any]:
        attempts = _attempts.get()
        retry = _retry.get()
        if attempts is not None:
            attempt = {"invocationId": str(uuid.uuid4()), "modelId": model_id}
            if retry is not None and retry.reason is not None:
                attempt["retryReason"] = retry.reason
            elif attempts:
                attempt["retryReason"] = "UNKNOWN"
            attempts.append(attempt)
            if retry is not None:
                retry.reason = None
        try:
            async for event in stream(*args, **kwargs):
                yield event
        except Exception as error:
            if attempts is not None and retry is not None:
                retry.reason = failure_category(error)
            raise

    model.stream = observed_stream
    return model
