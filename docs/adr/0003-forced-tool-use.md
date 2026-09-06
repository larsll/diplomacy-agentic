# 3. Orders and messages are extracted via forced tool-use, never parsed from free text

**Status:** Accepted

## Context

Diplomacy orders and negotiation messages must be reliably machine-readable to route, validate,
and adjudicate. Regexing structured data out of free-form model prose is brittle and silently
breaks whenever a model's phrasing shifts.

## Decision

Every Harness turn configures `submit_orders`, `send_message`, `end_negotiation`, and
`diary_entry` as forced tool-use actions (`toolChoice`), not optional/offered tools. A malformed or
unknown tool call is treated as a distinct, catchable failure (`AgentMalformedOutputError`) — not
something to recover by parsing the accompanying text.

## Consequences

- Adapter code (`lib/agents/harness_bridge.py` and friends) never parses model output from free
  text for orders/messages.
- `MALFORMED_OUTPUT` is one of the three canonical `DEGRADED_EVENT` reasons (alongside
  `ILLEGAL_ORDER` and `TIMEOUT`).
- A code-review checklist item exists specifically to catch any future adapter code that
  regresses this ("No adapter code parses model output from free text where forced tool-use was
  specified" — [../checklists/code-review.md](../checklists/code-review.md)).
