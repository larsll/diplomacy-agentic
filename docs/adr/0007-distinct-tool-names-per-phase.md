# 7. Give phase-specific signals their own tool name instead of overloading one

**Status:** Accepted

## Context

The original design let `submit_orders` mean "readiness" during negotiation and "real orders"
during the orders phase — two different meanings under one tool name. This reliably confused
models: they believed they'd already submitted real orders (skipping the real call later, hitting
fallback-to-HOLD), and/or all powers spuriously signaled readiness in round 1 (killing
negotiation).

## Decision

Give each phase-specific signal its own distinct, unambiguous tool name instead of reusing one
across phases with different meanings — the same pattern already used for `diary_entry`.
`end_negotiation` (no-arg) was added as the negotiation-round readiness signal, distinct from
`submit_orders`'s orders-phase meaning.

## Consequences

- `submit_orders` calls during negotiation are tolerated (some models call it out of habit) but
  never persisted or executed either way.
- This is the pattern to follow for any future phase-specific signal — a new tool name, not a
  reused one with a different per-phase meaning.
- Combines with [0006](0006-no-allowed-tools-restriction.md): distinct tool names + prompt text is
  the only pattern that's actually worked for phase-specific tool guidance.
