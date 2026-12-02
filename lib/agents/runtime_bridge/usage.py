"""Aggregate Runtime telemetry and account for a logical turn exactly once."""

from __future__ import annotations

import logging
import os
import random
import time
from collections.abc import Mapping, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any

import boto3
from botocore.exceptions import ClientError

from config.catalog import (
    AmbiguousModelError,
    UnknownModelError,
    find_entry,
    is_subscription_billed,
    load_catalog,
    resolve_provider,
)

from .client import RuntimeModelInvocation

logger = logging.getLogger(__name__)

_CATALOG_PATH = Path(__file__).parents[2] / "config" / "model-catalog.json"
# DynamoDB cancels a transaction with these reasons when it conflicts with another in-flight
# transaction or is throttled; unlike ConditionalCheckFailed they say nothing about duplicates.
_TRANSIENT_CANCELLATIONS = frozenset(
    {"TransactionConflict", "ThrottlingError", "ProvisionedThroughputExceeded"}
)
_ACCOUNTING_ATTEMPTS = 5
_ACCOUNTING_BACKOFF_S = 0.1


def aggregate_usage(invocations: list[RuntimeModelInvocation]) -> dict[str, Any]:
    """Build the embedded frame payload for one logical turn."""
    invocation_payloads = [
        {
            "invocationId": invocation.invocation_id,
            "modelId": invocation.model_id,
            **({"provider": invocation.provider} if invocation.provider else {}),
            "inputTokens": invocation.input_tokens,
            "outputTokens": invocation.output_tokens,
            "cacheReadInputTokens": invocation.cache_read_input_tokens,
            "cacheWriteInputTokens": invocation.cache_write_input_tokens,
            "latencyMs": invocation.latency_ms,
        }
        for invocation in invocations
    ]
    total_cost, assumptions = compute_cost_usd(invocations)
    return {
        "invocations": invocation_payloads,
        "inputTokens": sum(item.input_tokens for item in invocations),
        "outputTokens": sum(item.output_tokens for item in invocations),
        "cacheReadInputTokens": sum(item.cache_read_input_tokens for item in invocations),
        "cacheWriteInputTokens": sum(item.cache_write_input_tokens for item in invocations),
        "latencyMs": sum(item.latency_ms for item in invocations),
        "costUsd": float(total_cost) if total_cost is not None else None,
        "assumptions": assumptions,
    }


def _catalog_entry(
    catalog: Sequence[Mapping[str, Any]], invocation: RuntimeModelInvocation
) -> dict[str, Any] | None:
    """Price by the (provider, modelId) pair; a bare legacy modelId must resolve unambiguously."""
    try:
        provider = invocation.provider or resolve_provider(catalog, invocation.model_id)
        return dict(find_entry(catalog, provider, invocation.model_id))
    except (UnknownModelError, AmbiguousModelError):
        return None


def compute_cost_usd(
    invocations: list[RuntimeModelInvocation],
    catalog: Sequence[Mapping[str, Any]] | None = None,
) -> tuple[Decimal | None, list[str]]:
    """Calculate measured usage cost from the versioned local model catalog.

    Unknown cost is ``None``, never zero: unpriced models and subscription-billed models have no
    measurable USD cost.
    """
    catalog = catalog if catalog is not None else load_catalog(_CATALOG_PATH)
    total = Decimal("0")
    assumptions: list[str] = []
    for invocation in invocations:
        entry = _catalog_entry(catalog, invocation)
        label = (
            f"{invocation.provider}/{invocation.model_id}"
            if invocation.provider
            else (invocation.model_id)
        )
        if is_subscription_billed(entry):
            return None, [f"{label} is subscription-billed; its USD cost is not measured."]
        if entry is None or "inputPricePer1k" not in entry or "outputPricePer1k" not in entry:
            return None, [f"No complete pricing is configured for {label}."]
        input_price = Decimal(str(entry["inputPricePer1k"]))
        output_price = Decimal(str(entry["outputPricePer1k"]))
        cache_read_price = Decimal(str(entry.get("cacheReadPricePer1k", input_price)))
        cache_write_price = Decimal(str(entry.get("cacheWritePricePer1k", input_price)))
        if "cacheReadPricePer1k" not in entry and invocation.cache_read_input_tokens:
            assumptions.append(f"{label}: cache-read tokens billed at input rate.")
        if "cacheWritePricePer1k" not in entry and invocation.cache_write_input_tokens:
            assumptions.append(f"{label}: cache-write tokens billed at input rate.")
        uncached_input_tokens = max(
            0,
            invocation.input_tokens
            - invocation.cache_read_input_tokens
            - invocation.cache_write_input_tokens,
        )
        total += (
            Decimal(uncached_input_tokens) * input_price
            + Decimal(invocation.output_tokens) * output_price
            + Decimal(invocation.cache_read_input_tokens) * cache_read_price
            + Decimal(invocation.cache_write_input_tokens) * cache_write_price
        ) / Decimal("1000")
    return total, assumptions


def account_invocation_costs(game_id: str, invocations: list[RuntimeModelInvocation]) -> list[str]:
    """Atomically account each measured Runtime call exactly once by invocation ID.

    A call whose cost cannot be recorded is logged at ERROR with its cost and the others are
    still accounted: the model call has already been paid for, so it must not discard the turn.
    """
    assumptions: list[str] = []
    for invocation in invocations:
        cost_usd, invocation_assumptions = compute_cost_usd([invocation])
        assumptions.extend(invocation_assumptions)
        if cost_usd is None:
            continue
        try:
            account_turn_cost(game_id, f"invocation:{invocation.invocation_id}", cost_usd)
        except Exception:
            logger.exception(
                "Spend accounting failed; cost not recorded: game=%s invocation=%s cost_usd=%s",
                game_id,
                invocation.invocation_id,
                cost_usd,
            )
    return assumptions


def _cancellation_codes(error: ClientError) -> list[str | None]:
    return [reason.get("Code") for reason in error.response.get("CancellationReasons", [])]


def account_turn_cost(game_id: str, logical_turn_id: str, cost_usd: Decimal | None) -> bool:
    """Atomically add a turn's cost once, returning false for an already-accounted turn.

    The transaction's first item is the idempotency ``Put``; only its ``ConditionalCheckFailed``
    cancellation means "already accounted". Up to seven turns update the same ``META`` item
    concurrently, so a ``TransactionConflict`` (or throttling) cancellation is retried with
    jitter, and the error is raised if the cost still cannot be recorded.
    """
    if cost_usd is None:
        return False
    table_name = os.environ["GAMES_TABLE_NAME"]
    game_key = f"GAME#{game_id}"
    transaction = [
        {
            "Put": {
                "TableName": table_name,
                "Item": {
                    "PK": {"S": game_key},
                    "SK": {"S": f"USAGE#{logical_turn_id}"},
                    "costUsd": {"N": str(cost_usd)},
                },
                "ConditionExpression": "attribute_not_exists(PK)",
            }
        },
        {
            "Update": {
                "TableName": table_name,
                "Key": {"PK": {"S": game_key}, "SK": {"S": "META"}},
                "UpdateExpression": "ADD totalSpendUsd :cost",
                "ExpressionAttributeValues": {":cost": {"N": str(cost_usd)}},
            }
        },
    ]
    for attempt in range(_ACCOUNTING_ATTEMPTS):
        try:
            boto3.client("dynamodb").transact_write_items(TransactItems=transaction)
        except ClientError as error:
            if error.response["Error"]["Code"] != "TransactionCanceledException":
                raise
            codes = _cancellation_codes(error)
            if codes and codes[0] == "ConditionalCheckFailed":
                return False
            if not _TRANSIENT_CANCELLATIONS.intersection(codes):
                raise
            if attempt == _ACCOUNTING_ATTEMPTS - 1:
                raise
            time.sleep(random.uniform(0, _ACCOUNTING_BACKOFF_S * 2**attempt))
        else:
            return True
    raise AssertionError("unreachable")  # pragma: no cover
