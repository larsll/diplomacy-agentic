"""Conversation history windowed by game year, keeping the power's own diary entries.

Trimming is deterministic and makes no model call, so it cannot fail the way summarization did
(#138). History only changes when a new game year pushes the oldest one out, because any edit to
the head of the history invalidates the provider's prompt cache.
"""

import json
import re
from typing import Any

from strands import Agent
from strands.agent.conversation_manager import ConversationManager
from strands.types.content import Message
from strands.types.exceptions import ContextWindowOverflowException

DEFAULT_KEEP_YEARS = 5

_PHASE_HEADER = re.compile(r"^(\d{4}-(?:SPRING|FALL|WINTER)(?:-[A-Z]+)*)")
_YEAR = re.compile(r"^(\d{4})-")
_DIGEST_HEADER = "Your private diary entries from earlier game years"
_DIGEST_ACK = "Understood. I will treat my earlier diary entries as background."


def _text_phase(text: str) -> str | None:
    """Return the game phase a turn prompt is about.

    Prompts open with the phase (`<phase> Negotiation round 1`, `<phase> Orders.`). Older sessions
    stored prompts that end with the game state as one line of JSON instead.
    """
    header = _PHASE_HEADER.match(text)
    if header:
        return header.group(1)
    last_line = text.rstrip().rsplit("\n", 1)[-1]
    try:
        state = json.loads(last_line)
    except ValueError:
        return None
    phase = state.get("phase") if isinstance(state, dict) else None
    return phase if isinstance(phase, str) and _YEAR.match(phase) else None


def _text_blocks(message: Message) -> list[str]:
    return [
        block["text"]
        for block in message.get("content", [])
        if isinstance(block, dict) and isinstance(block.get("text"), str)
    ]


def _is_digest(message: Message) -> bool:
    texts = _text_blocks(message)
    return message.get("role") == "user" and bool(texts) and texts[0].startswith(_DIGEST_HEADER)


def _message_phase(message: Message) -> str | None:
    if message.get("role") != "user" or _is_digest(message):
        return None
    for text in _text_blocks(message):
        phase = _text_phase(text)
        if phase is not None:
            return phase
    return None


def _message_years(messages: list[Message]) -> list[int | None]:
    """Give every message the game year of the latest prompt at or before it."""
    years: list[int | None] = []
    current: int | None = None
    for message in messages:
        phase = _message_phase(message)
        if phase is not None:
            match = _YEAR.match(phase)
            current = int(match.group(1)) if match else current
        years.append(current)
    first_known = next((year for year in years if year is not None), None)
    return [first_known if year is None else year for year in years]


def _has_block(message: Message, key: str) -> bool:
    return any(isinstance(block, dict) and key in block for block in message.get("content", []))


def _diary_entries(messages: list[Message]) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    phase = ""
    for message in messages:
        phase = _message_phase(message) or phase
        if message.get("role") != "assistant":
            continue
        for block in message.get("content", []):
            tool_use = block.get("toolUse") if isinstance(block, dict) else None
            if not isinstance(tool_use, dict) or tool_use.get("name") != "diary_entry":
                continue
            tool_input = tool_use.get("input")
            if not isinstance(tool_input, dict):
                continue
            summary = str(tool_input.get("summary", "")).strip()
            plan = str(tool_input.get("plan", "")).strip()
            if summary or plan:
                entries.append({"phase": phase, "summary": summary, "plan": plan})
    return entries


def _digest_messages(entries: list[dict[str, str]]) -> list[Message]:
    lines = [
        f"{_DIGEST_HEADER}, oldest first (the rest of that history was dropped to fit the "
        "context window):"
    ]
    for entry in entries:
        lines.append(f"\n[written before {entry['phase'] or 'an earlier phase'}]")
        if entry["summary"]:
            lines.append(f"Summary: {entry['summary']}")
        if entry["plan"]:
            lines.append(f"Plan: {entry['plan']}")
    return [
        {"role": "user", "content": [{"text": "\n".join(lines)}]},
        {"role": "assistant", "content": [{"text": _DIGEST_ACK}]},
    ]


class YearWindowConversationManager(ConversationManager):
    def __init__(self, keep_years: int = DEFAULT_KEEP_YEARS) -> None:
        super().__init__()
        if keep_years < 1:
            raise ValueError("keep_years must be at least 1")
        self.keep_years = keep_years
        self._diary_entries: list[dict[str, str]] = []

    @property
    def _years_in_context(self) -> int:
        """``keep_years`` complete earlier years plus the current, still unfinished, one."""
        return self.keep_years + 1

    def restore_from_session(self, state: dict[str, Any]) -> list[Message] | None:
        if state.get("__name__") != self.__class__.__name__:
            # Sessions written by the former summarizing manager keep only their trim offset.
            self.removed_message_count = int(state.get("removed_message_count", 0))
            return None
        super().restore_from_session(state)
        self._diary_entries = list(state.get("diary_entries", []))
        return _digest_messages(self._diary_entries) if self._diary_entries else None

    def get_state(self) -> dict[str, Any]:
        return {"diary_entries": self._diary_entries, **super().get_state()}

    def apply_management(self, agent: Agent, **kwargs: Any) -> None:
        self._trim(agent, self._years_in_context)

    def reduce_context(self, agent: Agent, e: Exception | None = None, **kwargs: Any) -> None:
        years = len(dict.fromkeys(year for year in _message_years(agent.messages) if year))
        # An overflow always drops at least the oldest year, even inside the window.
        keep = self._years_in_context if e is None else min(self._years_in_context, years - 1)
        if keep >= 1 and self._trim(agent, keep):
            return
        if e is not None:
            raise ContextWindowOverflowException(
                "Cannot reduce context: the history spans a single game year"
            ) from e

    def _trim(self, agent: Agent, keep_years: int) -> bool:
        messages = agent.messages
        years = _message_years(messages)
        distinct = list(dict.fromkeys(year for year in years if year is not None))
        if len(distinct) <= keep_years:
            return False
        cut = years.index(distinct[-keep_years])
        # A kept history must open with a prompt, never with a tool result.
        while cut < len(messages) and (
            messages[cut].get("role") != "user" or _has_block(messages[cut], "toolResult")
        ):
            cut += 1
        if cut == 0 or cut >= len(messages):
            return False

        synthetic = 2 if len(messages) > 1 and _is_digest(messages[0]) else 0
        self._diary_entries += _diary_entries(messages[:cut])
        self.removed_message_count += cut - synthetic
        head = _digest_messages(self._diary_entries) if self._diary_entries else []
        messages[:] = head + messages[cut:]
        return True
