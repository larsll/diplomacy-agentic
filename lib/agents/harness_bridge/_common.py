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


def _usage_from_metadata(metadata: Any) -> dict[str, int] | None:
    """Extract a normalized token-usage record from an AgentCore Harness `metadata` stream
    event, or None if the event carries no usable usage (e.g. a model provider that does not
    report it, or a shape we do not recognize).

    Field names are authoritative per the AWS `InvokeHarness` API reference:
    `usage.inputTokens`, `usage.outputTokens`, `usage.cacheReadInputTokens`,
    `usage.cacheWriteInputTokens` (plus `usage.totalTokens`, `metrics.latencyMs`).
    """
    if not isinstance(metadata, Mapping):
        return None
    usage = metadata.get("usage")
    if not isinstance(usage, Mapping):
        return None

    def _as_non_negative_int(value: Any) -> int:
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0

    return {
        "inputTokens": _as_non_negative_int(usage.get("inputTokens")),
        "outputTokens": _as_non_negative_int(usage.get("outputTokens")),
        "cacheReadInputTokens": _as_non_negative_int(usage.get("cacheReadInputTokens")),
        "cacheWriteInputTokens": _as_non_negative_int(usage.get("cacheWriteInputTokens")),
    }


def _compute_cost_usd(
    usage: Mapping[str, int], model_id: str | None
) -> tuple[float, bool, list[str]]:
    """Compute the dollar cost of one Harness invocation from the model catalog.

    Cache-read and cache-write tokens are billed separately from uncached input, per the
    catalog's `cacheReadPricePer1k` / `cacheWritePricePer1k` (falling back to
    `inputPricePer1k` when absent). Returns `(cost_usd, cost_computed, assumptions)`;
    `cost_computed` is False (cost 0.0) when the model is not in the catalog or has no
    pricing - the usage record is still persisted so the tokens are never silently dropped.
    """
    assumptions: list[str] = []
    if model_id is None:
        return 0.0, False, ["modelId absent from invocation context; cost not computed"]
    entry = _model_catalog_by_id().get(model_id)
    if entry is None:
        return 0.0, False, [f"model '{model_id}' not in model catalog; cost not computed"]

    input_price = entry.get("inputPricePer1k")
    output_price = entry.get("outputPricePer1k")
    if input_price is None and output_price is None:
        return 0.0, False, [f"model '{model_id}' has no pricing in catalog; cost not computed"]
    if input_price is None:
        assumptions.append("no inputPricePer1k in catalog; input tokens billed as 0")
        input_price = 0
    if output_price is None:
        assumptions.append("no outputPricePer1k in catalog; output tokens billed as 0")
        output_price = 0

    cache_read_price = entry.get("cacheReadPricePer1k")
    if cache_read_price is None:
        if usage.get("cacheReadInputTokens"):
            cache_read_price = input_price
            assumptions.append("no cacheReadPricePer1k in catalog; billed at input price")
        else:
            cache_read_price = 0
    cache_write_price = entry.get("cacheWritePricePer1k")
    if cache_write_price is None:
        if usage.get("cacheWriteInputTokens"):
            cache_write_price = input_price
            assumptions.append("no cacheWritePricePer1k in catalog; billed at input price")
        else:
            cache_write_price = 0

    cost = (
        usage.get("inputTokens", 0) * input_price
        + usage.get("cacheReadInputTokens", 0) * cache_read_price
        + usage.get("cacheWriteInputTokens", 0) * cache_write_price
        + usage.get("outputTokens", 0) * output_price
    ) / 1000
    return float(cost), True, assumptions


def _record_invocation_usage(
    game_id: str,
    phase: str | None,
    power: str | None,
    model_id: str | None,
    usage: dict[str, int] | None,
    latency_ms: int | float | None = None,
) -> None:
    """Best-effort persistence of one Harness invocation's token usage + computed cost.

    Writes a `USAGE_REPORTED` frame (one per invocation, so retries/confirmation/salvage calls
    each get their own record) and atomically adds the computed cost to the game's
    `totalSpendUsd`. Any failure is logged, never raised: usage accounting must not break a
    turn, and a missing record is strictly better than a failed game step.
    """
    from datetime import UTC, datetime
    from decimal import Decimal

    import boto3

    # Local import to avoid a layer cycle (orchestration -> agents).
    from orchestration.frame_writer import write_frames

    if usage is None:
        # No metadata event at all (e.g. the Harness stream never reported usage for this
        # invocation) is not the same as a verified zero-token call - don't let an empty dict
        # collapse into a false "costComputed: true, cost: 0.0" that silently undercounts spend.
        cost_usd, cost_computed, assumptions = 0.0, False, [
            "usage metadata missing from Harness response; cost not computed"
        ]
    else:
        cost_usd, cost_computed, assumptions = _compute_cost_usd(usage, model_id)
    payload: dict[str, Any] = {
        "power": power,
        "modelId": model_id,
        "costUsd": cost_usd,
        "costComputed": cost_computed,
    }
    if assumptions:
        payload["assumptions"] = assumptions
    if usage is not None:
        payload.update(usage)
    if latency_ms is not None:
        payload["latencyMs"] = latency_ms
    if phase is not None:
        payload["phase"] = phase

    try:
        write_frames(
            game_id,
            [
                {
                    "type": "USAGE_REPORTED",
                    "phase": phase or "unknown",
                    "timestamp": datetime.now(UTC).isoformat(),
                    "payload": payload,
                }
            ],
        )
        if cost_computed:
            games_table = boto3.resource("dynamodb").Table(os.environ["GAMES_TABLE_NAME"])
            games_table.update_item(
                Key={"PK": f"GAME#{game_id}", "SK": "META"},
                UpdateExpression="ADD totalSpendUsd :c",
                ExpressionAttributeValues={":c": Decimal(str(cost_usd))},
            )
        _log_event(
            logging.INFO,
            "Recorded Harness invocation usage",
            **{"gameId": game_id, "power": power, "model": model_id, "phase": phase,
               "usage": usage, "costUsd": cost_usd, "costComputed": cost_computed},
        )
    except Exception as error:  # noqa: BLE001 - usage accounting is best-effort by design
        _log_event(
            logging.WARNING, "Failed to record Harness invocation usage", **{"error": repr(error)}
        )
