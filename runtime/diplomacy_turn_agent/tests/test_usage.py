import time

import main
import pytest


def _metadata_event(usage: dict[str, int]) -> dict[str, object]:
    return {"metadata": {"usage": usage, "metrics": {"latencyMs": 42}}}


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
        "global.anthropic.claude-sonnet-5",
    )

    assert usage is not None
    assert usage["inputTokens"] == 9376
    assert usage["cacheReadInputTokens"] == 9000
    assert usage["cacheWriteInputTokens"] == 365
    assert usage["latencyMs"] == 42
    assert usage["modelId"] == "global.anthropic.claude-sonnet-5"


@pytest.mark.parametrize(
    "model_id", ["qwen.qwen3-32b", "openai.gpt-oss-120b", "global.openai.gpt-5.6-terra"]
)
def test_openai_usage_keeps_input_tokens_inclusive_of_cache(model_id: str) -> None:
    usage = main._usage_from_event(
        _metadata_event({"inputTokens": 500, "outputTokens": 4, "cacheReadInputTokens": 400}),
        time.monotonic(),
        model_id,
    )

    assert usage is not None
    assert usage["inputTokens"] == 500
    assert usage["cacheReadInputTokens"] == 400
