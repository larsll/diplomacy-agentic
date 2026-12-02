"""Pre-flight game cost estimate built from measured per-model token profiles.

``config/model-cost-profile.json`` holds, per model and per logical-turn kind, the token usage
measured in real games (regenerate it with ``scripts/build_cost_profile.py``). Prompt size grows
as the agent's session history accumulates, so input tokens are a linear function of the season
index, capped at the largest size observed. Prices always come from the model catalog.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from agents.runtime_bridge.client import RuntimeModelInvocation
from agents.runtime_bridge.usage import compute_cost_usd
from config.catalog import find_entry, is_subscription_billed, load_catalog, resolve_provider

PROFILE_PATH = Path(__file__).parent.parent / "config" / "model-cost-profile.json"

NEGOTIATION = "NEGOTIATION"
DIARY = "DIARY"
ORDERS = "ORDERS"
NARRATION = "NARRATION"

_TOKEN_KEYS = ("input", "output", "cacheRead", "cacheWrite")


def load_profile() -> dict[str, Any]:
    with PROFILE_PATH.open(encoding="utf-8") as profile_file:
        profile: dict[str, Any] = json.load(profile_file)
    return profile


def season_index(game_turn: int, season: int) -> int:
    """Index of a phase from the start of the game: spring=0, fall=1, winter=2 of each year."""
    return game_turn * 3 + season


def turn_tokens(entry: Mapping[str, Any], index: int) -> dict[str, float]:
    """Expected token totals of one logical turn at the given season index."""
    prompt = min(
        max(entry["inputIntercept"] + entry["inputSlope"] * index, entry["inputMin"]),
        entry["inputMax"],
    )
    cache_read = min(max(entry["cacheReadIntercept"] + entry["cacheReadSlope"] * index, 0), prompt)
    cache_write = min(
        max(entry["cacheWriteIntercept"] + entry["cacheWriteSlope"] * index, 0),
        prompt - cache_read,
    )
    return {
        "input": prompt,
        "output": entry["output"],
        "cacheRead": cache_read,
        "cacheWrite": cache_write,
    }


def estimate_cost(
    config: Mapping[str, Any],
    profile: Mapping[str, Any] | None = None,
    game_turns: int | None = None,
    catalog: Iterable[Mapping[str, Any]] | None = None,
) -> dict[str, float]:
    """Estimate the cost range of a full game, bounded by the configured turn limit.

    Powers on subscription billing are left out: their usage has no USD price.
    """
    profile = profile if profile is not None else load_profile()
    catalog = list(catalog if catalog is not None else load_catalog())
    powers = [
        selection
        for selection in config["powers"].values()
        if not is_subscription_billed(
            find_entry(catalog, selection["provider"], selection["modelId"])
        )
    ]
    timing = config["timing"]
    turns = game_turns if game_turns is not None else timing["maxGameTurns"]
    activity = profile["activity"]
    rounds = timing["maxNegotiationRounds"] * activity["negotiationRoundFraction"]
    totals: dict[tuple[str, str], dict[str, float]] = defaultdict(
        lambda: dict.fromkeys(_TOKEN_KEYS, 0.0)
    )

    def add(provider: str, model_id: str, kind: str, count: float, index: int) -> None:
        models = profile["models"]
        entry = models.get(model_id, {}).get(kind) or profile["default"][kind]
        for key, value in turn_tokens(entry, index).items():
            totals[provider, model_id][key] += value * count

    narrator = profile["narratorModelId"]
    narrator_provider = resolve_provider(catalog, narrator)
    # A diary entry is recorded when the phase after the one it reflects on begins, so its prompt
    # is sized for the following season (and the profile was fitted to that same labelling).
    for game_turn in range(turns):
        for season in (0, 1):
            index = season_index(game_turn, season)
            add(
                narrator_provider,
                narrator,
                NARRATION,
                activity["narrationsPerMovementPhase"],
                index,
            )
            for selection in powers:
                provider, model_id = selection["provider"], selection["modelId"]
                add(provider, model_id, NEGOTIATION, rounds, index)
                add(provider, model_id, DIARY, activity["diaryPerMovementPhase"], index + 1)
                add(
                    provider,
                    model_id,
                    ORDERS,
                    1 + activity["retreatOrdersPerMovementPhase"],
                    index,
                )
        adjustment_index = season_index(game_turn, 2)
        for selection in powers:
            provider, model_id = selection["provider"], selection["modelId"]
            add(
                provider, model_id, DIARY, activity["diaryPerAdjustmentPhase"], adjustment_index + 1
            )
            add(provider, model_id, ORDERS, activity["ordersPerAdjustmentPhase"], adjustment_index)

    expected = 0.0
    for (provider, model_id), tokens in totals.items():
        # Cost is linear in tokens, so one pseudo-invocation of the totals prices the model.
        cost, _ = compute_cost_usd(
            [
                RuntimeModelInvocation(
                    invocation_id="",
                    model_id=model_id,
                    provider=provider,
                    input_tokens=round(tokens["input"]),
                    output_tokens=round(tokens["output"]),
                    cache_read_input_tokens=round(tokens["cacheRead"]),
                    cache_write_input_tokens=round(tokens["cacheWrite"]),
                    latency_ms=0,
                )
            ],
            catalog,
        )
        if cost is None:
            raise LookupError(f"No complete pricing is configured for {model_id}.")
        expected += float(cost)
    spread = profile["range"]
    return {
        "minimum": round(expected * spread["low"], 2),
        "maximum": round(expected * spread["high"], 2),
    }
