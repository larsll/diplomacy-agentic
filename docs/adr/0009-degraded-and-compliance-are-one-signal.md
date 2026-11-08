# 9. Degraded behavior and rules compliance are one reason-coded signal

**Status:** Accepted

## Context

"Did this model behave badly" and "is this model rules-compliant" could be tracked as two separate
metrics, but they describe the same underlying event: a power's turn didn't produce a valid,
on-time, well-formed action, and a fallback was applied.

## Decision

Every such event is written as one `DEGRADED_EVENT` frame with a `reason` code
(`ILLEGAL_ORDER` | `MALFORMED_OUTPUT` | `TIMEOUT`, plus the infrastructure-side `UNEXPECTED_ERROR`,
`AGENT_BUSY`, `PROVIDER_NOT_CONFIGURED`, `PROVIDER_AUTH_FAILED`, and
`PROVIDER_POLICY_VIOLATION`), a `fallback` (`HOLD`/`SKIP`), and a `stage`
identifying which phase produced it. The Scoreboard's compliance metric is a count of these frames
broken out by reason — not a separately maintained "compliance score." Throttling retries (transient,
infrastructure-side — see [../architecture/orchestration.md](../architecture/orchestration.md)) are
explicitly excluded, since they say nothing about model quality.

## Consequences

- No parallel bookkeeping to keep in sync — one frame type is both the debugging signal (Replay UI)
  and the aggregate metric (Scoreboard).
- Adding a new failure mode means adding a new `reason` value to the same frame type, not a new
  metric.
