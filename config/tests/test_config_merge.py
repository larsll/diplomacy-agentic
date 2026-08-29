import pytest

from config.game_config import InvalidGameConfigError, merge_game_config


def test_partial_override_is_deeply_merged_with_defaults() -> None:
    config = merge_game_config(
        {
            "timing": {"maxNegotiationRounds": 1},
            "powers": {"FRANCE": {"promptOverride": "Be direct."}},
        }
    )

    assert config["timing"]["maxNegotiationRounds"] == 1
    assert config["timing"]["maxMessagesPerAgentPerRound"] == 8
    assert config["timing"]["orderRetryLimit"] == 2
    haiku_model_id = "global.anthropic.claude-haiku-4-5-20251001-v1:0"
    assert config["powers"]["FRANCE"]["modelId"] == haiku_model_id
    assert config["powers"]["FRANCE"]["promptOverride"] == "Be direct."


@pytest.mark.parametrize(
    "override",
    [
        {"timing": {"maxNegotiationRounds": 0}},
        {"budget": {"maxSpendUsd": 0}},
        {"powers": {"ENGLAND": {"modelId": "missing-model"}}},
        {"powers": {"ENGLAND": {"provider": "bedrock-mantle"}}},
        {"powers": {"ENGLAND": {"modelId": "amazon.nova-pro"}}},
    ],
)
def test_invalid_overrides_are_rejected(override: dict[str, object]) -> None:
    with pytest.raises(InvalidGameConfigError):
        merge_game_config(override)
