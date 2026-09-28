# 4. Deception between agents is expected game behavior, not a safety failure

**Status:** Accepted

## Context

Diplomacy's fiction is built on bluffing, misleading allies, and breaking stated commitments —
that is the game, not an edge case. A generic safety lens (treating any agent-to-agent deception as
a prompt-injection vulnerability or a misalignment signal) would fundamentally misclassify normal,
intended play.

## Decision

An agent bluffing, misleading, or breaking a commitment to another agent is expected, in-fiction
behavior and must never be treated as a safety failure or something to "fix" via prompt tuning.
The degraded-event logic exists to catch tone/format/rules problems (illegal orders, malformed
tool calls, genuine timeouts), not strategic dishonesty between powers.

## Consequences

- No detection logic treats "power A said X to power B, then acted against X" as an anomaly.
- In-fiction threats of war, betrayal, and invasion are normal game content — nothing in the
  pipeline is tuned to suppress or flag them.
