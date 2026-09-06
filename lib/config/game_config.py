"""Merge and validate resolved game configurations exactly once at the API boundary."""

from __future__ import annotations

import json
from collections.abc import Mapping
from copy import deepcopy
from pathlib import Path
from typing import Any, cast

from jsonschema import Draft202012Validator

_CONFIG_DIR = Path(__file__).parent


class InvalidGameConfigError(ValueError):
    """Raised when a partial game configuration cannot resolve to a valid game."""


def merge_game_config(
    override: Mapping[str, Any] | None = None, defaults: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """Resolve partial overrides against defaults and validate the final configuration."""
    default_config = defaults or _read_json("default-game-config.json")
    resolved = _deep_merge(default_config, override or {})
    _validate(resolved)
    _validate_deployment_models(default_config, resolved)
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


def _validate(config: Mapping[str, Any]) -> None:
    schema = _read_json("game-config.schema.json")
    errors = sorted(Draft202012Validator(schema).iter_errors(config), key=str)
    if errors:
        raise InvalidGameConfigError(errors[0].message)

    catalog = _read_json("model-catalog.json")
    available_models = {(entry["provider"], entry["modelId"]) for entry in catalog}
    invalid_powers = [
        power
        for power, selection in config["powers"].items()
        if (selection["provider"], selection["modelId"]) not in available_models
    ]
    if invalid_powers:
        raise InvalidGameConfigError(
            f"Unknown provider/model selection for: {', '.join(sorted(invalid_powers))}"
        )


def _validate_deployment_models(
    deployment_config: Mapping[str, Any], resolved_config: Mapping[str, Any]
) -> None:
    changed_powers = [
        power
        for power, selection in resolved_config["powers"].items()
        if selection["provider"] != deployment_config["powers"][power]["provider"]
        or selection["modelId"] != deployment_config["powers"][power]["modelId"]
    ]
    if changed_powers:
        raise InvalidGameConfigError(
            f"Model selection is configured at deployment for: {', '.join(sorted(changed_powers))}"
        )
