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
    assert config["timing"]["maxImmobilizedSeasons"] == 1
    default_model_id = "google.gemma-4-31b"
    assert config["powers"]["FRANCE"]["modelId"] == default_model_id
    assert config["powers"]["FRANCE"]["promptOverride"] == "Be direct."


@pytest.mark.parametrize(
    "override",
    [
        {"timing": {"maxNegotiationRounds": 0}},
        {"timing": {"maxImmobilizedSeasons": -1}},
        {"timing": {"maxImmobilizedSeasons": 11}},
        {"budget": {"maxSpendUsd": 0}},
        {"powers": {"ENGLAND": {"modelId": "missing-model"}}},
        {"powers": {"ENGLAND": {"provider": "bedrock"}}},
        {"powers": {"ENGLAND": {"provider": "bedrock-runtime"}}},
        {"powers": {"ENGLAND": {"modelId": "amazon.nova-pro"}}},
    ],
)
def test_invalid_overrides_are_rejected(override: dict[str, object]) -> None:
    with pytest.raises(InvalidGameConfigError):
        merge_game_config(override)


@pytest.mark.parametrize("value", [0, -2, 2.5, "3"])
def test_invalid_memory_window_is_rejected(value: object) -> None:
    with pytest.raises(InvalidGameConfigError):
        merge_game_config({"powers": {"ENGLAND": {"memoryWindowYears": value}}})


def test_any_catalog_model_can_be_selected_per_game() -> None:
    config = merge_game_config(
        {
            "powers": {
                "ENGLAND": {
                    "provider": "bedrock-runtime",
                    "modelId": "global.anthropic.claude-haiku-4-5-20251001-v1:0",
                }
            }
        }
    )

    assert (
        config["powers"]["ENGLAND"]["modelId"] == "global.anthropic.claude-haiku-4-5-20251001-v1:0"
    )


def test_memory_window_defaults_to_five_and_is_overridable_per_power() -> None:
    config = merge_game_config({"powers": {"FRANCE": {"memoryWindowYears": 2}}})

    assert config["powers"]["FRANCE"]["memoryWindowYears"] == 2
    assert config["powers"]["ENGLAND"]["memoryWindowYears"] == 5
