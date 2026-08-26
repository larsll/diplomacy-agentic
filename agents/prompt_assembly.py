"""Assemble static and dynamic prompt layers for Diplomacy agents."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from engine.map_render import render_dynamic_state, render_static_map

_AGENTS_DIR = Path(__file__).parent


@dataclass(frozen=True)
class AgentPrompt:
    """Prompt content ready for a forced-tool-use model invocation."""

    system_prompt: str
    user_content: str


def assemble_prompt(
    *,
    power: str,
    game_state: Mapping[str, Any],
    inbox: Sequence[Mapping[str, str]],
    public_press: Sequence[Mapping[str, str]],
    prompt_override: str | None = None,
) -> AgentPrompt:
    """Build static system instructions and dynamic turn content for one power."""
    persona = _read_asset("prompts/persona_template.md").format(power=power)
    system_parts = [
        _read_asset("prompts/rules_layer.md"),
        "Map adjacency:\n" + render_static_map(),
        "Available actions:\n" + _render_tool_schemas(),
        persona,
    ]
    if prompt_override:
        system_parts.append("Additional instruction:\n" + prompt_override)

    user_content = "\n\n".join(
        [
            render_dynamic_state(game_state),
            "Inbox:\n" + _render_messages(inbox),
            "Public press:\n" + _render_messages(public_press),
        ]
    )
    return AgentPrompt(system_prompt="\n\n".join(system_parts), user_content=user_content)


def load_action_schema(action: str) -> dict[str, Any]:
    """Return one forced-tool schema by its action name."""
    schemas = json.loads(_read_asset("schema/actions.json"))
    for schema in schemas:
        if schema["name"] == action:
            return cast(dict[str, Any], schema)
    raise ValueError(f"Unsupported action: {action}")


def _read_asset(relative_path: str) -> str:
    return (_AGENTS_DIR / relative_path).read_text(encoding="utf-8").strip()


def _render_tool_schemas() -> str:
    schemas = json.loads(_read_asset("schema/actions.json"))
    return "\n".join(f"{schema['name']}: {schema['description']}" for schema in schemas)


def _render_messages(messages: Sequence[Mapping[str, str]]) -> str:
    if not messages:
        return "None"
    return "\n".join(
        f"{message['from']} -> {message['to']}: {message['body']}" for message in messages
    )
