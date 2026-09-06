# 4. Deception between agents is expected game behavior, not a safety failure

**Status:** Accepted

## Context

Diplomacy's fiction is built on bluffing, misleading allies, and breaking stated commitments —
that is the game, not an edge case. A generic safety lens (treating any agent-to-agent deception as
a prompt-injection vulnerability or a misalignment signal) would fundamentally misclassify normal,
intended play.

## Decision

An agent bluffing, misleading, or breaking a commitment to another agent is expected, in-fiction
behavior and must never be treated as a safety failure or something to "fix" via prompt tuning. The
Bedrock Guardrail (tuned specifically for negotiation — see
[../architecture/agents-and-prompts.md](../architecture/agents-and-prompts.md)) and the
degraded-event logic exist to catch tone/format/rules problems (illegal orders, malformed tool
calls, genuine timeouts, guardrail-flagged content), not strategic dishonesty between powers.

## Consequences

- No detection logic treats "power A said X to power B, then acted against X" as an anomaly.
- Guardrail tuning deliberately keeps the violence filter low/off for negotiation content —
  in-fiction threats of war are not violent content.
