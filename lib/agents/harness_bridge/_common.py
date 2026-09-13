"""Shared logging/config constants and helpers for the harness_bridge package."""

import json
import logging
import os
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any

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
# through (e.g. the generic lambda_handler path, only exercised directly by tests today) -
# matches the config default.
_DEFAULT_MODEL_CALL_TIMEOUT_SECONDS = 90


@lru_cache(maxsize=1)
def _model_catalog_by_id() -> Mapping[str, Mapping[str, Any]]:
    catalog = json.loads(_MODEL_CATALOG_PATH.read_text(encoding="utf-8"))
    return {entry["modelId"]: entry for entry in catalog}
