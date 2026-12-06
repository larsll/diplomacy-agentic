"""Merge and validate resolved game configurations exactly once at the API boundary."""

from __future__ import annotations

import json
import math
from collections.abc import Collection, Mapping
from copy import deepcopy
from pathlib import Path
from typing import Any, cast

from jsonschema import Draft202012Validator

from config.catalog import (
    InvalidCatalogError,
    effective_params,
    entry_key,
    is_external_provider,
    load_catalog,
)

_CONFIG_DIR = Path(__file__).parent


class InvalidGameConfigError(ValueError):
    """Raised when a partial game configuration cannot resolve to a valid game."""


def merge_game_config(
    override: Mapping[str, Any] | None = None,
    defaults: Mapping[str, Any] | None = None,
    enabled_providers: Collection[str] | None = None,
) -> dict[str, Any]:
    """Resolve partial overrides against defaults and validate the final configuration.

    When `enabled_providers` is given, external providers outside it are rejected so a disabled
    provider can never reach game persistence or start.
    """
    if override is None:
        override = {}
    elif not isinstance(override, Mapping):
        raise InvalidGameConfigError("Game configuration must be a JSON object")
    if "promptVersion" in override:
        raise InvalidGameConfigError("promptVersion is set by the system and cannot be overridden")
    default_config = deepcopy(defaults or _read_json("default-game-config.json"))
    for selection in default_config.get("powers", {}).values():
        selection.pop("reasoningParams", None)
    for power, selection in (
        override.get("powers", {}).items() if isinstance(override.get("powers"), Mapping) else ()
    ):
        if not isinstance(selection, Mapping) or power not in default_config.get("powers", {}):
            continue
        default_selection = default_config["powers"][power]
        if any(
            key in selection and selection[key] != default_selection.get(key)
            for key in ("provider", "modelId")
        ):
            default_selection.pop("reasoningLevel", None)
    resolved = _deep_merge(default_config, override)
    _reject_non_finite_numbers(resolved)
    _validate(resolved, enabled_providers)
    _normalize_integers(resolved)
    return cast(dict[str, Any], resolved)


def _read_json(filename: str) -> Any:
    with (_CONFIG_DIR / filename).open(encoding="utf-8") as config_file:
        return json.load(config_file)


def _deep_merge(default: Any, override: Any) -> Any:
    if isinstance(default, Mapping) and isinstance(override, Mapping):
        merged = cast(dict[str, Any], deepcopy(dict(default)))
        for key, value in override.items():
            merged[key] = _deep_merge(merged[key], value) if key in merged else deepcopy(value)
        return merged
    return deepcopy(override)


def _reject_non_finite_numbers(value: Any) -> None:
    """JSON parsers accept NaN, Infinity and 1e999; DynamoDB and the schema bounds cannot."""
    if isinstance(value, float) and not math.isfinite(value):
        raise InvalidGameConfigError("Numbers in the game configuration must be finite")
    if isinstance(value, Mapping):
        for item in value.values():
            _reject_non_finite_numbers(item)
    elif isinstance(value, list):
        for item in value:
            _reject_non_finite_numbers(item)


def _normalize_integers(config: dict[str, Any]) -> None:
    """Store integer settings as ints: the schema accepts 2.0, but ``range(2.0)`` fails later."""
    timing = config["timing"]
    for key, value in timing.items():
        if isinstance(value, float):
            timing[key] = int(value)
    for selection in config["powers"].values():
        if isinstance(selection.get("memoryWindowYears"), float):
            selection["memoryWindowYears"] = int(selection["memoryWindowYears"])


def _validate(config: Mapping[str, Any], enabled_providers: Collection[str] | None) -> None:
    schema = _read_json("game-config.schema.json")
    errors = sorted(Draft202012Validator(schema).iter_errors(config), key=str)
    if errors:
        raise InvalidGameConfigError(errors[0].message)

    catalog = {entry_key(entry): entry for entry in load_catalog()}
    invalid_powers = [
        power
        for power, selection in config["powers"].items()
        if (selection["provider"], selection["modelId"]) not in catalog
    ]
    if invalid_powers:
        raise InvalidGameConfigError(
            f"Unknown provider/model selection for: {', '.join(sorted(invalid_powers))}"
        )
    deprecated_powers = [
        power
        for power, selection in config["powers"].items()
        if catalog[(selection["provider"], selection["modelId"])].get("deprecated", False)
    ]
    if deprecated_powers:
        raise InvalidGameConfigError(
            "Deprecated models cannot be used for new games: "
            f"{', '.join(sorted(deprecated_powers))}"
        )
    for power, selection in config["powers"].items():
        entry = catalog[(selection["provider"], selection["modelId"])]
        reasoning = entry.get("reasoning")
        level = selection.get("reasoningLevel")
        if reasoning is None:
            if level is not None:
                raise InvalidGameConfigError(f"{power}: model does not support reasoning levels")
            continue
        level = level if level is not None else reasoning["default"]
        try:
            params = effective_params(entry, level)
        except InvalidCatalogError as error:
            raise InvalidGameConfigError(f"{power}: {error}") from error
        selection["reasoningLevel"] = level
        selection["reasoningParams"] = params
    if enabled_providers is not None:
        disabled_providers = sorted(
            {
                selection["provider"]
                for selection in config["powers"].values()
                if is_external_provider(selection["provider"])
                and selection["provider"] not in enabled_providers
            }
        )
        if disabled_providers:
            raise InvalidGameConfigError(
                f"Provider is not enabled for this deployment: {', '.join(disabled_providers)}"
            )
