import copy
import json
from pathlib import Path

import pytest

import config.game_config
from config.game_config import InvalidGameConfigError, merge_game_config


def test_partial_override_is_deeply_merged_with_defaults() -> None:
    config = merge_game_config(
        {
            "timing": {"maxNegotiationRounds": 1},
            "powers": {"FRANCE": {"additionalInstructions": "Be direct."}},
        }
    )

    assert config["timing"]["maxNegotiationRounds"] == 1
    assert config["timing"]["maxMessagesPerAgentPerRound"] == 8
    assert config["timing"]["orderRetryLimit"] == 2
    assert config["timing"]["maxImmobilizedSeasons"] == 1
    default_model_id = "global.moonshotai.kimi-k3"
    assert config["powers"]["FRANCE"]["modelId"] == default_model_id
    assert config["powers"]["FRANCE"]["additionalInstructions"] == "Be direct."


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"timing": {"maxNegotiationRounds": 0}}, "0 is less than the minimum of 1"),
        ({"timing": {"maxImmobilizedSeasons": -1}}, "-1 is less than the minimum of 0"),
        ({"timing": {"maxImmobilizedSeasons": 11}}, "11 is greater than the maximum of 10"),
        ({"budget": {"maxSpendUsd": 0}}, "0 is less than or equal to the minimum of 0"),
        ({"powers": {"ENGLAND": {"modelId": "missing-model"}}}, "Unknown provider/model.*ENGLAND"),
        # Rejected by the schema's provider enum, not by the catalog lookup.
        ({"powers": {"ENGLAND": {"provider": "bedrock"}}}, "'bedrock' is not one of"),
        # A valid provider paired with another provider's model fails the catalog lookup.
        # ENGLAND's default model is on bedrock-runtime, so pair it with bedrock-mantle.
        (
            {"powers": {"ENGLAND": {"provider": "bedrock-mantle"}}},
            "Unknown provider/model.*ENGLAND",
        ),
        (
            {"powers": {"ENGLAND": {"modelId": "amazon.nova-pro"}}},
            "Unknown provider/model.*ENGLAND",
        ),
        ({"bogus": 1}, "Additional properties are not allowed"),
        ({"timing": {"bogus": 1}}, "Additional properties are not allowed"),
        ({"powers": {"ATLANTIS": {}}}, "Additional properties are not allowed"),
        ({"timing": None}, "None is not of type 'object'"),
        ({"powers": {"ENGLAND": None}}, "None is not of type 'object'"),
        ({"powers": {"ENGLAND": {"additionalInstructions": "x" * 5001}}}, "is too long"),
        ({"powers": {"ENGLAND": {"promptOverride": "Be direct."}}}, "Additional properties"),
        ({"promptVersion": "v9"}, "set by the system"),
        ({"timing": {"modelCallTimeoutSeconds": 901}}, "greater than the maximum of 900"),
        ({"budget": {"maxSpendUsd": 1e9}}, "greater than the maximum of 100000"),
        ({"budget": {"maxSpendUsd": float("inf")}}, "must be finite"),
        ({"budget": {"maxSpendUsd": float("nan")}}, "must be finite"),
        ({"timing": {"orderRetryLimit": True}}, "is not of type 'integer'"),
        ({"timing": {"orderRetryLimit": 1.5}}, "is not of type 'integer'"),
        ({"powers": {"ENGLAND": {"memoryWindowYears": 101}}}, "greater than the maximum of 100"),
    ],
)
def test_invalid_overrides_are_rejected(override: dict[str, object], message: str) -> None:
    with pytest.raises(InvalidGameConfigError, match=message):
        merge_game_config(override)


def test_all_invalid_catalog_selections_are_reported_together() -> None:
    with pytest.raises(InvalidGameConfigError, match="ENGLAND, FRANCE"):
        merge_game_config(
            {
                "powers": {
                    "FRANCE": {"modelId": "missing-model"},
                    "ENGLAND": {"modelId": "missing-model"},
                }
            }
        )


@pytest.mark.parametrize("value", [0, -2, 2.5, "3"])
def test_invalid_memory_window_is_rejected(value: object) -> None:
    with pytest.raises(InvalidGameConfigError):
        merge_game_config({"powers": {"ENGLAND": {"memoryWindowYears": value}}})


def test_the_schema_provider_enum_matches_the_provider_registry() -> None:
    config_dir = Path(config.game_config.__file__).parent
    schema = json.loads((config_dir / "game-config.schema.json").read_text(encoding="utf-8"))
    registry = json.loads((config_dir / "providers.json").read_text(encoding="utf-8"))

    assert sorted(schema["$defs"]["power"]["properties"]["provider"]["enum"]) == sorted(registry)


def test_merge_does_not_mutate_its_inputs() -> None:
    defaults = merge_game_config()
    snapshot = copy.deepcopy(defaults)
    override = {"powers": {"FRANCE": {"additionalInstructions": "Be direct."}}}

    merged = merge_game_config(override, defaults=defaults)
    merged["powers"]["ENGLAND"]["additionalInstructions"] = "changed"

    assert defaults == snapshot
    assert override == {"powers": {"FRANCE": {"additionalInstructions": "Be direct."}}}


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


def test_additional_instructions_of_the_maximum_length_is_accepted() -> None:
    config = merge_game_config({"powers": {"ENGLAND": {"additionalInstructions": "x" * 5000}}})

    assert len(config["powers"]["ENGLAND"]["additionalInstructions"]) == 5000


@pytest.mark.parametrize("override", [[], 0, False, "", "text", 1.5])
def test_a_non_object_configuration_is_rejected(override: object) -> None:
    with pytest.raises(InvalidGameConfigError, match="must be a JSON object"):
        merge_game_config(override)  # type: ignore[arg-type]


def test_integer_settings_given_as_whole_floats_are_stored_as_ints() -> None:
    config = merge_game_config(
        {
            "timing": {"orderRetryLimit": 2.0, "maxGameTurns": 3.0},
            "powers": {"FRANCE": {"memoryWindowYears": 2.0}},
        }
    )

    assert config["timing"]["orderRetryLimit"] == 2
    assert type(config["timing"]["orderRetryLimit"]) is int
    assert type(config["timing"]["maxGameTurns"]) is int
    assert type(config["powers"]["FRANCE"]["memoryWindowYears"]) is int
    assert type(config["budget"]["maxSpendUsd"]) is float


def test_the_prompt_version_comes_from_the_defaults() -> None:
    config = merge_game_config(defaults={**merge_game_config(), "promptVersion": "ssm-v7"})

    assert config["promptVersion"] == "ssm-v7"
