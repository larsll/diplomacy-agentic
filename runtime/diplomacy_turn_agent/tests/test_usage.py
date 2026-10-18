import time

import main
import pytest


def _metadata_event(usage: dict[str, int]) -> dict:
    return {"metadata": {"usage": usage, "metrics": {"latencyMs": 42}}}


@pytest.fixture(autouse=True)
def model_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DIPLOMACY_MODEL_ID", "eu.anthropic.claude-sonnet-5")
    monkeypatch.delenv("DIPLOMACY_MODEL_API_FORMAT", raising=False)


def test_converse_usage_reports_cache_tokens_as_subset_of_input() -> None:
    usage = main._usage_from_event(
        _metadata_event(
            {
                "inputTokens": 11,
                "outputTokens": 4,
                "cacheReadInputTokens": 9000,
                "cacheWriteInputTokens": 365,
            }
        ),
        time.monotonic(),
    )

    assert usage is not None
    assert usage["inputTokens"] == 9376
    assert usage["cacheReadInputTokens"] == 9000
    assert usage["cacheWriteInputTokens"] == 365
    assert usage["latencyMs"] == 42


@pytest.mark.parametrize("api_format", ["chat_completions", "responses"])
def test_openai_usage_keeps_input_tokens_inclusive_of_cache(
    monkeypatch: pytest.MonkeyPatch, api_format: str
) -> None:
    monkeypatch.setenv("DIPLOMACY_MODEL_API_FORMAT", api_format)

    usage = main._usage_from_event(
        _metadata_event({"inputTokens": 500, "outputTokens": 4, "cacheReadInputTokens": 400}),
        time.monotonic(),
    )

    assert usage is not None
    assert usage["inputTokens"] == 500
    assert usage["cacheReadInputTokens"] == 400
