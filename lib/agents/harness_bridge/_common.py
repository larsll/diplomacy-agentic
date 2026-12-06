"""Shared logging/config constants and helpers for the harness_bridge package."""

import json
import logging
import os
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any

from agents.adapter_types import ProviderConfigurationError
from config.catalog import (
    UnknownModelError,
    find_entry,
    is_external_provider,
    load_catalog,
    resolve_provider,
)

logger = logging.getLogger(__name__)
logger.setLevel(os.environ.get("LOG_LEVEL", "INFO"))


def _log_event(level: int, message: str, **fields: Any) -> None:
    # Lambda's default text formatter only renders attributes referenced in its format string, so
    # logger.info(msg, extra={...}) silently drops the extra dict in CloudWatch - inline the
    # fields into the message text itself so they always show up.
    logger.log(level, "%s %s", message, json.dumps(fields, default=str))


_MODEL_CATALOG_PATH = Path(__file__).parent.parent.parent / "config" / "model-catalog.json"
# Bounds how many in-session corrections a negotiation turn gets before falling back to SKIP -
# keeps a single confused model from looping indefinitely on one power's turn.
_MAX_TOOL_CORRECTION_ATTEMPTS = 2
# Bounds re-asks for the best-effort diary and narrator turns (issue #43): unlike order-critical
# handlers these are not game-blocking, but a single confused model response should not silently
# produce an empty diary or blank narration. 2 retries (3 total attempts) matches the negotiation
# handler's correction budget and keeps latency bounded for a non-critical phase.
_MAX_DIARY_NARRATOR_RETRY_ATTEMPTS = 2
# A diary summary shorter than this (after stripping whitespace) is treated as a degenerate
# near-empty answer (e.g. gemma returning summary="." / plan=":") - rejected and re-asked rather
# than persisted, so "empty" diaries are not written to the frame log (issue #43 follow-up).
_MIN_DIARY_SUMMARY_LENGTH = 10
# A narrator overview/summary shorter than this (after stripping whitespace) is treated as a
# degenerate near-empty answer (e.g. narrate(overview="", summary=".")) - rejected and re-asked
# rather than persisted, since narrativeSummary carries forward as the game's running summary and
# narration is injected into every power's next negotiation-round prompt (issue #52). Lower than
# _MIN_DIARY_SUMMARY_LENGTH because real narration text is legitimately allowed to be terse.
_MIN_NARRATION_FIELD_LENGTH = 3
# Falls back to this when a handler has no config.timing.modelCallTimeoutSeconds to thread
# through; matches the config default.
_DEFAULT_MODEL_CALL_TIMEOUT_SECONDS = 90


def _timeout_detail(timeout_s: int) -> str:
    """Detail for a TIMEOUT degrade, so a model-call timeout is not mistaken for an infra one."""
    return f"The model did not answer within the {timeout_s}s call limit."


def _memory_window_years(event: Mapping[str, Any]) -> int | None:
    """The power's resolved ``memoryWindowYears`` from the game config, or ``None`` if unset.

    The API layer merges and validates it once (ADR 0008); this only forwards it to the Runtime.
    """
    config = event.get("config")
    powers = config.get("powers") if isinstance(config, Mapping) else None
    entry = powers.get(event.get("power")) if isinstance(powers, Mapping) else None
    value = entry.get("memoryWindowYears") if isinstance(entry, Mapping) else None
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _additional_instructions(event: Mapping[str, Any]) -> str | None:
    """The power's resolved ``additionalInstructions`` from the game config, or ``None``.

    Validated once in the API layer (ADR 0008); this only forwards it to the Runtime, which
    appends it to the neutral persona.
    """
    config = event.get("config")
    powers = config.get("powers") if isinstance(config, Mapping) else None
    entry = powers.get(event.get("power")) if isinstance(powers, Mapping) else None
    value = entry.get("additionalInstructions") if isinstance(entry, Mapping) else None
    return value if isinstance(value, str) and value.strip() else None


def _reasoning_config(event: Mapping[str, Any]) -> dict[str, Any] | None:
    config = event.get("config")
    powers = config.get("powers") if isinstance(config, Mapping) else None
    entry = powers.get(event.get("power")) if isinstance(powers, Mapping) else None
    if not isinstance(entry, Mapping) or "reasoningLevel" not in entry:
        return None
    return {"level": entry["reasoningLevel"], "params": entry["reasoningParams"]}


@lru_cache(maxsize=1)
def _catalog() -> list[dict[str, Any]]:
    return load_catalog(_MODEL_CATALOG_PATH)


def _model_catalog_entry(provider: str | None, model_id: str) -> Mapping[str, Any]:
    """Catalog entry for the requested model, keyed by the ``(provider, modelId)`` pair.

    Without a provider (in-flight/legacy events) the bare ID resolves only while exactly one
    provider offers it; an ambiguous ID raises ``AmbiguousModelError``. The legacy AgentCore
    Harness only serves Bedrock models, so an external provider is a configuration error. A model
    missing from the catalog yields an empty entry, as before.
    """
    catalog = _catalog()
    try:
        resolved = provider or resolve_provider(catalog, model_id)
    except UnknownModelError:
        return {}
    if is_external_provider(resolved):
        raise ProviderConfigurationError(
            "The AgentCore Harness path does not support external providers"
        )
    try:
        return find_entry(catalog, resolved, model_id)
    except UnknownModelError:
        return {}
