# 8. Config merge and validation happen once, in the API layer

**Status:** Accepted

## Context

A `GameConfig` is assembled by deep-merging a partial per-game override onto stage defaults, then
validated against `game-config.schema.json`. This could in principle happen lazily wherever a
value is first read, or once up front.

## Decision

Merging and validation happen exactly once, in `create_game` (the API Lambda), before
`StartExecution`. The Step Functions execution always receives a fully resolved `GameConfig` as
its input and never merges or re-validates anything mid-execution.

## Consequences

- The state machine and every Lambda it invokes can assume a complete, valid, already-resolved
  config — no defensive re-merging logic anywhere downstream.
- A config bug is caught synchronously in the `create_game` response, before any spend occurs, not
  partway through a running game.
