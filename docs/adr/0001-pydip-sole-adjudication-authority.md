# 1. `pydip` is the sole authority for order legality and adjudication

**Status:** Accepted

## Context

The system needs a rules-exact resolver for simultaneous Diplomacy orders (movement, support,
convoy, retreats, builds — DATC edge cases included). LLMs are used for negotiation and order
proposal but are unreliable at exact rules adjudication.

## Decision

`pydip` (forked into `engine/vendor/pydip/`, wrapped by `engine/adjudicator.py`) is the sole source
of truth for order legality and game-state resolution. No LLM is ever asked to judge legality or
resolve orders; a candidate order is validated against the engine before being accepted from an
agent, and adjudication itself always runs through the engine.

## Consequences

- Illegal-order retry loops and `DEGRADED_EVENT` fallback-to-HOLD logic key off the engine's
  validation result, not a model's self-assessment.
- The DATC test suite (`engine/tests/test_datc_cases.py`) is the project's ground truth and the
  highest-priority suite to keep green.
- See [../architecture/engine.md](../architecture/engine.md) for implementation detail.
