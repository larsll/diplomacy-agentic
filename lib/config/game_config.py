"""Merge and validate resolved game configurations exactly once at the API boundary."""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping
from copy import deepcopy
from pathlib import Path
from typing import Any, cast

from jsonschema import Draft202012Validator

from config.catalog import entry_key, is_external_provider, load_catalog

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
    default_config = defaults or _read_json("default-game-config.json")
    resolved = _deep_merge(default_config, override or {})
    _validate(resolved, enabled_providers)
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


def _validate(config: Mapping[str, Any], enabled_providers: Collection[str] | None) -> None:
    schema = _read_json("game-config.schema.json")
    errors = sorted(Draft202012Validator(schema).iter_errors(config), key=str)
    if errors:
        raise InvalidGameConfigError(errors[0].message)

    available_models = {entry_key(entry) for entry in load_catalog()}
    invalid_powers = [
        power
        for power, selection in config["powers"].items()
        if (selection["provider"], selection["modelId"]) not in available_models
    ]
    if invalid_powers:
        raise InvalidGameConfigError(
            f"Unknown provider/model selection for: {', '.join(sorted(invalid_powers))}"
        )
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
