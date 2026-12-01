# 3. Orders and messages are extracted via forced tool-use, never parsed from free text

**Status:** Accepted

## Context

Diplomacy orders and negotiation messages must be reliably machine-readable to route, validate,
and adjudicate. Regexing structured data out of free-form model prose is brittle and silently
breaks whenever a model's phrasing shifts.

## Decision

Every Runtime turn offers the `submit_orders`, `send_messages`, `end_negotiation`, and
`diary_entry` tools (the Narrator offers `narrate`) and extracts orders and messages only from
tool calls. `toolChoice` is not forced: the Runtime lets the model decide, and the harness bridge
corrects a reply without a tool call in the same session. That correction retry counts against
`orderRetryLimit`, and a reply that still has no tool call degrades as `MALFORMED_OUTPUT`. A
malformed or unknown tool call is a distinct, catchable failure (`AgentMalformedOutputError`) —
never something to recover by parsing the accompanying text.

Forcing `toolChoice` is not used because providers can reject a forced tool choice combined with
reasoning, and one code path for every model keeps behavior comparable across the catalog.

## Consequences

- Adapter code (`lib/agents/harness_bridge.py` and friends) never parses model output from free
  text for orders/messages.
- `MALFORMED_OUTPUT` is one of the three canonical `DEGRADED_EVENT` reasons (alongside
  `ILLEGAL_ORDER` and `TIMEOUT`).
- A code-review checklist item exists specifically to catch any future adapter code that
  regresses this ("No adapter code parses model output from free text where forced tool-use was
  specified" — [../checklists/code-review.md](../checklists/code-review.md)).
