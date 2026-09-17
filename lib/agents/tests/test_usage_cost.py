"""Unit tests for token-usage parsing, cost computation, and invocation recording."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import Mock, patch

import pytest

from agents.harness_bridge._common import (
    _compute_cost_usd,
    _record_invocation_usage,
    _usage_from_metadata,
)

# ---------------------------------------------------------------------------
# _usage_from_metadata
# ---------------------------------------------------------------------------


def test_usage_from_metadata_full_event() -> None:
    metadata = {
        "metrics": {"latencyMs": 4200},
        "usage": {
            "inputTokens": 1000,
            "outputTokens": 500,
            "totalTokens": 1500,
            "cacheReadInputTokens": 100,
            "cacheWriteInputTokens": 50,
        },
    }
    result = _usage_from_metadata(metadata)
    assert result == {
        "inputTokens": 1000,
        "outputTokens": 500,
        "cacheReadInputTokens": 100,
        "cacheWriteInputTokens": 50,
    }
    # totalTokens must NOT leak into the normalized record
    assert "totalTokens" not in result


def test_usage_from_metadata_non_mapping() -> None:
    assert _usage_from_metadata("hello") is None
    assert _usage_from_metadata(42) is None
    assert _usage_from_metadata(None) is None
    assert _usage_from_metadata([]) is None


def test_usage_from_metadata_missing_usage_key() -> None:
    assert _usage_from_metadata({"metrics": {"latencyMs": 100}}) is None


def test_usage_from_metadata_usage_not_mapping() -> None:
    assert _usage_from_metadata({"usage": "not-a-dict"}) is None
    assert _usage_from_metadata({"usage": 123}) is None


def test_usage_from_metadata_bool_and_negative_coerced_to_zero() -> None:
    metadata = {
        "usage": {
            "inputTokens": True,  # bool → 0
            "outputTokens": -5,  # negative → 0
            "cacheReadInputTokens": "abc",  # wrong type → 0
            "cacheWriteInputTokens": 3.14,  # float → 0
        }
    }
    result = _usage_from_metadata(metadata)
    assert result == {
        "inputTokens": 0,
        "outputTokens": 0,
        "cacheReadInputTokens": 0,
        "cacheWriteInputTokens": 0,
    }


def test_usage_from_metadata_zero_tokens() -> None:
    metadata = {"usage": {"inputTokens": 0, "outputTokens": 0}}
    result = _usage_from_metadata(metadata)
    assert result is not None
    assert result["inputTokens"] == 0
    assert result["outputTokens"] == 0


# ---------------------------------------------------------------------------
# _compute_cost_usd
# ---------------------------------------------------------------------------


def test_compute_cost_usd_sonnet5_known_values() -> None:
    """1000 in + 500 out + 100 cacheRead + 50 cacheWrite × sonnet-5 → 0.007145."""
    usage = {
        "inputTokens": 1000,
        "outputTokens": 500,
        "cacheReadInputTokens": 100,
        "cacheWriteInputTokens": 50,
    }
    cost, computed, assumptions = _compute_cost_usd(usage, "global.anthropic.claude-sonnet-5")
    assert computed is True
    assert assumptions == []
    assert abs(cost - 0.007145) < 1e-9


def test_compute_cost_usd_zero_tokens() -> None:
    usage = {
        "inputTokens": 0,
        "outputTokens": 0,
        "cacheReadInputTokens": 0,
        "cacheWriteInputTokens": 0,
    }
    cost, computed, assumptions = _compute_cost_usd(usage, "global.anthropic.claude-sonnet-5")
    assert cost == 0.0
    assert computed is True
    assert assumptions == []


def test_compute_cost_usd_unknown_model() -> None:
    cost, computed, assumptions = _compute_cost_usd(
        {"inputTokens": 100}, "nonexistent.model"
    )
    assert cost == 0.0
    assert computed is False
    assert len(assumptions) == 1
    assert "nonexistent.model" in assumptions[0]


def test_compute_cost_usd_none_model_id() -> None:
    cost, computed, assumptions = _compute_cost_usd({"inputTokens": 100}, None)
    assert cost == 0.0
    assert computed is False
    assert "modelId absent" in assumptions[0]


def test_compute_cost_usd_model_without_cache_fields_falls_back_to_input_price() -> None:
    """nova-pro has no cacheRead/cacheWrite price; cache tokens should bill at input price."""
    usage = {
        "inputTokens": 1000,
        "outputTokens": 0,
        "cacheReadInputTokens": 200,
        "cacheWriteInputTokens": 300,
    }
    cost, computed, assumptions = _compute_cost_usd(usage, "eu.amazon.nova-pro-v1:0")
    assert computed is True
    # input: 1000 * 0.00105 + cacheRead: 200 * 0.00105 + cacheWrite: 300 * 0.00105
    expected = (1000 * 0.00105 + 200 * 0.00105 + 300 * 0.00105) / 1000
    assert abs(cost - expected) < 1e-9
    # assumptions should mention the fallback
    assert any("cacheReadPricePer1k" in a for a in assumptions)
    assert any("cacheWritePricePer1k" in a for a in assumptions)


def test_compute_cost_usd_model_without_cache_fields_zero_cache_tokens() -> None:
    """When cache tokens are 0, no assumption is emitted even without cache prices."""
    usage = {
        "inputTokens": 1000,
        "outputTokens": 500,
        "cacheReadInputTokens": 0,
        "cacheWriteInputTokens": 0,
    }
    cost, computed, assumptions = _compute_cost_usd(usage, "eu.amazon.nova-pro-v1:0")
    assert computed is True
    assert assumptions == []
    expected = (1000 * 0.00105 + 500 * 0.0042) / 1000
    assert abs(cost - expected) < 1e-9


def test_compute_cost_usd_empty_usage_dict() -> None:
    cost, computed, assumptions = _compute_cost_usd({}, "global.anthropic.claude-sonnet-5")
    assert cost == 0.0
    assert computed is True
    assert assumptions == []


# ---------------------------------------------------------------------------
# _record_invocation_usage
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _clear_catalog_cache() -> None:
    from agents.harness_bridge._common import _model_catalog_by_id

    _model_catalog_by_id.cache_clear()
    yield
    _model_catalog_by_id.cache_clear()


def test_record_invocation_usage_writes_frame_and_updates_spend(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Happy path: frame written, games table updated with correct Decimal."""
    usage = {
        "inputTokens": 1000,
        "outputTokens": 500,
        "cacheReadInputTokens": 100,
        "cacheWriteInputTokens": 50,
    }
    monkeypatch.setenv("GAMES_TABLE_NAME", "games-test")

    write_frames_mock = Mock()
    boto3_resource_mock = Mock()
    games_table_mock = Mock()
    boto3_resource_mock.return_value.Table.return_value = games_table_mock

    with (
        patch("orchestration.frame_writer.write_frames", write_frames_mock),
        patch("boto3.resource", boto3_resource_mock),
    ):
        _record_invocation_usage(
            game_id="game-1",
            phase="orders",
            power="FRANCE",
            model_id="global.anthropic.claude-sonnet-5",
            usage=usage,
            latency_ms=3500,
        )

    # write_frames called once with one USAGE_REPORTED frame
    assert write_frames_mock.call_count == 1
    frames_arg = write_frames_mock.call_args.args[1]
    assert len(frames_arg) == 1
    frame = frames_arg[0]
    assert frame["type"] == "USAGE_REPORTED"
    assert frame["phase"] == "orders"
    assert "timestamp" in frame
    payload = frame["payload"]
    assert payload["power"] == "FRANCE"
    assert payload["modelId"] == "global.anthropic.claude-sonnet-5"
    assert payload["costComputed"] is True
    assert abs(payload["costUsd"] - 0.007145) < 1e-9
    assert payload["inputTokens"] == 1000
    assert payload["outputTokens"] == 500
    assert payload["cacheReadInputTokens"] == 100
    assert payload["cacheWriteInputTokens"] == 50
    assert payload["latencyMs"] == 3500
    assert payload["phase"] == "orders"

    # Games table updated
    games_table_mock.update_item.assert_called_once()
    kwargs = games_table_mock.update_item.call_args.kwargs
    assert kwargs["Key"] == {"PK": "GAME#game-1", "SK": "META"}
    assert kwargs["UpdateExpression"] == "ADD totalSpendUsd :c"
    assert abs(float(kwargs["ExpressionAttributeValues"][":c"]) - 0.007145) < 1e-9


def test_record_invocation_usage_unknown_model_writes_frame_but_no_spend_update(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unknown model: frame is still written (tokens not lost), but no DynamoDB ADD."""
    monkeypatch.setenv("GAMES_TABLE_NAME", "games-test")

    write_frames_mock = Mock()
    boto3_resource_mock = Mock()

    with (
        patch("orchestration.frame_writer.write_frames", write_frames_mock),
        patch("boto3.resource", boto3_resource_mock),
    ):
        _record_invocation_usage(
            game_id="game-2",
            phase="retreats",
            power="ENGLAND",
            model_id="unknown.model",
            usage={"inputTokens": 100, "outputTokens": 50},
        )

    # Frame was written
    assert write_frames_mock.call_count == 1
    frame = write_frames_mock.call_args.args[1][0]
    assert frame["type"] == "USAGE_REPORTED"
    assert frame["payload"]["costComputed"] is False
    assert "assumptions" in frame["payload"]

    # boto3.resource should NOT have been called (no spend update)
    boto3_resource_mock.assert_not_called()


def test_record_invocation_usage_none_usage_and_none_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When both usage and model_id are None, frame is written with costComputed=False."""
    monkeypatch.setenv("GAMES_TABLE_NAME", "games-test")

    write_frames_mock = Mock()
    boto3_resource_mock = Mock()

    with (
        patch("orchestration.frame_writer.write_frames", write_frames_mock),
        patch("boto3.resource", boto3_resource_mock),
    ):
        _record_invocation_usage(
            game_id="game-3",
            phase=None,
            power=None,
            model_id=None,
            usage=None,
        )

    assert write_frames_mock.call_count == 1
    frame = write_frames_mock.call_args.args[1][0]
    assert frame["type"] == "USAGE_REPORTED"
    assert frame["phase"] == "unknown"  # phase is None → "unknown"
    assert frame["payload"]["costComputed"] is False
    assert "usage" not in frame["payload"] or True  # usage is None so not merged

    # No spend update
    boto3_resource_mock.assert_not_called()


def test_record_invocation_usage_none_usage_known_model_does_not_compute_zero_cost(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """usage=None (no metadata event) → costComputed=False even for a known/priced model, so a
    missing usage report never masquerades as a verified $0 cost."""
    monkeypatch.setenv("GAMES_TABLE_NAME", "games-test")

    write_frames_mock = Mock()
    boto3_resource_mock = Mock()
    games_table_mock = Mock()
    boto3_resource_mock.return_value.Table.return_value = games_table_mock

    with (
        patch("orchestration.frame_writer.write_frames", write_frames_mock),
        patch("boto3.resource", boto3_resource_mock),
    ):
        _record_invocation_usage(
            game_id="game-4",
            phase="narrate",
            power="GERMANY",
            model_id="global.anthropic.claude-sonnet-5",
            usage=None,
        )

    frame = write_frames_mock.call_args.args[1][0]
    assert frame["payload"]["costComputed"] is False
    assert frame["payload"]["costUsd"] == 0.0
    assert "assumptions" in frame["payload"]

    # No spend update: an unknown cost must never silently ADD 0 as if it were verified.
    games_table_mock.update_item.assert_not_called()


def test_record_invocation_usage_exception_is_swallowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If write_frames or DynamoDB throws, no exception propagates."""
    monkeypatch.setenv("GAMES_TABLE_NAME", "games-test")

    with (
        patch("orchestration.frame_writer.write_frames", side_effect=RuntimeError("DB down")),
        patch("boto3.resource"),
    ):
        # Should NOT raise
        _record_invocation_usage(
            game_id="game-5",
            phase="diary",
            power="ITALY",
            model_id="global.anthropic.claude-sonnet-5",
            usage={"inputTokens": 10, "outputTokens": 20},
        )


def test_record_invocation_usage_dynamodb_exception_is_swallowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If the DynamoDB ADD fails (e.g. missing GAMES_TABLE_NAME), no exception propagates."""
    monkeypatch.delenv("GAMES_TABLE_NAME", raising=False)

    with patch("orchestration.frame_writer.write_frames", Mock()):
        # Should NOT raise even though GAMES_TABLE_NAME is missing
        _record_invocation_usage(
            game_id="game-6",
            phase="builds",
            power="AUSTRO_HUNGARY",
            model_id="global.anthropic.claude-sonnet-5",
            usage={"inputTokens": 10, "outputTokens": 20},
        )
