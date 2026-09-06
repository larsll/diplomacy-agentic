# 6. Do not use per-call `allowedTools` restriction

**Status:** Accepted (reverted attempt, 2026-08-29)

## Context

The Harness's CFN `Tools` list is static across every phase of a game — there's no per-phase tool
filtering at the resource level. The runtime `InvokeHarness` API accepts a per-call
`allowedTools: list[str]` parameter that its docstring describes as overriding the static `Tools`
list for one invocation, which looked like a cleaner alternative to giving phase-specific signals
distinct tool names (see [0007](0007-distinct-tool-names-per-phase.md)).

## Decision

Implemented and deployed `allowedTools`-based per-phase restriction once. The very next live game
failed 100% of every Harness invocation — every power, every phase, and the Narrator — all with
`AgentMalformedOutputError("Harness returned no tool use")`, regardless of which tool names were
passed. Reverted the same day. Root cause was unconfirmed at the time (no CloudWatch log access).

**Do not use `allowedTools` for phase-specific tool restriction.** Phase-specific tool guidance
goes through distinct tool names (`end_negotiation`, `diary_entry`, `narrate`) plus prompt text
only.

## Consequences

- If reconsidering `allowedTools` in the future, first confirm what it actually does server-side
  (e.g. via AWS support or updated documentation) before deploying it against a live game again.
- This is also why the log-access IAM policy was split (`docs/iam/agentic-developer-policy.json`)
  — investigating this class of failure needs `Describe*`/list log actions unconditioned by
  resource tag.
