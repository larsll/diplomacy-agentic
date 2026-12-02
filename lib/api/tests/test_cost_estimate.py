"""Tests for the measured pre-flight cost estimate."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from api.cost_estimate import estimate_cost, load_profile, turn_tokens
from config.catalog import load_catalog

_DEFAULT_CONFIG: dict[str, Any] = json.loads(
    (Path(__file__).parents[2] / "config" / "default-game-config.json").read_text(encoding="utf-8")
)
_CATALOG_MODELS = {
    entry["modelId"]
    for entry in json.loads(
        (Path(__file__).parents[2] / "config" / "model-catalog.json").read_text(encoding="utf-8")
    )
}


def _entry(**overrides: float) -> dict[str, float]:
    entry: dict[str, float] = {
        "inputIntercept": 10_000,
        "inputSlope": 5_000,
        "inputMin": 8_000,
        "inputMax": 30_000,
        "cacheReadIntercept": 0,
        "cacheReadSlope": 4_000,
        "cacheWriteIntercept": 500,
        "cacheWriteSlope": 0,
        "output": 400,
    }
    entry.update(overrides)
    return entry


def test_prompt_grows_with_season_index_up_to_the_observed_maximum() -> None:
    assert turn_tokens(_entry(), 0)["input"] == 10_000
    assert turn_tokens(_entry(), 2)["input"] == 20_000
    assert turn_tokens(_entry(), 50)["input"] == 30_000


def test_prompt_never_falls_below_the_observed_minimum() -> None:
    assert turn_tokens(_entry(inputIntercept=-50_000), 0)["input"] == 8_000


def test_cache_tokens_stay_within_the_prompt() -> None:
    tokens = turn_tokens(_entry(cacheReadSlope=1_000_000), 3)

    assert tokens["cacheRead"] == tokens["input"]
    assert tokens["cacheWrite"] == 0


def test_estimate_is_a_range_around_a_positive_expected_cost() -> None:
    estimate = estimate_cost(_DEFAULT_CONFIG)

    assert 0 < estimate["minimum"] < estimate["maximum"]


def test_estimate_grows_with_game_length_and_negotiation_rounds() -> None:
    longer = deepcopy(_DEFAULT_CONFIG)
    longer["timing"]["maxGameTurns"] += 2
    chattier = deepcopy(_DEFAULT_CONFIG)
    chattier["timing"]["maxNegotiationRounds"] += 1

    baseline = estimate_cost(_DEFAULT_CONFIG)["maximum"]

    assert estimate_cost(longer)["maximum"] > baseline
    assert estimate_cost(chattier)["maximum"] > baseline


def test_estimate_prices_each_powers_own_model() -> None:
    cheap = deepcopy(_DEFAULT_CONFIG)
    for selection in cheap["powers"].values():
        selection["modelId"] = "google.gemma-4-31b"
        selection["provider"] = "bedrock-mantle"

    assert estimate_cost(cheap)["maximum"] < estimate_cost(_DEFAULT_CONFIG)["maximum"] / 1.5


def test_model_without_a_measured_profile_falls_back_to_the_default_profile() -> None:
    profile = load_profile()
    unmeasured = deepcopy(_DEFAULT_CONFIG)
    for selection in unmeasured["powers"].values():
        selection["modelId"] = "mistral.devstral-2-123b"
        selection["provider"] = "bedrock-runtime"

    assert "mistral.devstral-2-123b" not in profile["models"]
    assert estimate_cost(unmeasured, profile)["minimum"] > 0


def test_subscription_billed_powers_are_left_out_of_the_estimate() -> None:
    catalog = load_catalog()
    subscription = {
        "provider": "ollama-cloud",
        "modelId": "flat-rate",
        "displayName": "Flat rate",
        "apiFormat": "responses",
        "billing": "subscription",
    }
    config = deepcopy(_DEFAULT_CONFIG)
    config["powers"]["FRANCE"] = {"provider": "ollama-cloud", "modelId": "flat-rate"}
    without_france = deepcopy(_DEFAULT_CONFIG)
    del without_france["powers"]["FRANCE"]

    assert estimate_cost(config, catalog=[*catalog, subscription]) == estimate_cost(
        without_france, catalog=catalog
    )


def test_unpriced_model_is_an_error() -> None:
    config = deepcopy(_DEFAULT_CONFIG)
    config["powers"]["FRANCE"]["modelId"] = "not-in-catalog"

    with pytest.raises(LookupError):
        estimate_cost(config)


def test_game_turns_override_replaces_the_configured_limit() -> None:
    one_turn = estimate_cost(_DEFAULT_CONFIG, game_turns=1)["maximum"]

    assert one_turn < estimate_cost(_DEFAULT_CONFIG)["maximum"] / 3


def test_profile_covers_every_turn_kind_for_the_default_profile_and_narrator() -> None:
    profile = load_profile()

    assert set(profile["default"]) == {"NEGOTIATION", "DIARY", "ORDERS", "NARRATION"}
    assert "NARRATION" in profile["models"][profile["narratorModelId"]]
    assert profile["range"]["low"] < 1.0 < profile["range"]["high"]


def test_profile_only_measures_catalog_models() -> None:
    assert set(load_profile()["models"]) <= _CATALOG_MODELS
