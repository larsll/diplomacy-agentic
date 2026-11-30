# ADRs (Architecture Decision Records)

Short, dated, immutable records of decisions with lasting rationale — not restated documentation.
Once accepted, an ADR is not edited to reflect new circumstances; a later decision that changes or
reverses one gets its own new ADR that references and supersedes it. Living architecture
documentation lives in [../architecture/](../architecture/) instead.

| # | Title | Status |
|---|---|---|
| [0001](0001-pydip-sole-adjudication-authority.md) | `pydip` is the sole authority for order legality and adjudication | Accepted |
| [0002](0002-neutral-personas.md) | Persona prompts are structurally neutral across powers by default | Accepted |
| [0003](0003-forced-tool-use.md) | Orders and messages are extracted via forced tool-use, never parsed from free text | Accepted |
| [0004](0004-deception-is-not-a-safety-failure.md) | Deception between agents is expected game behavior, not a safety failure | Accepted |
| [0005](0005-agentcore-harness-and-memory.md) | AgentCore Harness + private Memory is the MVP agent execution layer | Accepted |
| [0006](0006-no-allowed-tools-restriction.md) | `allowedTools` in the static model definition, not per-call | Accepted (updated 2026-09-12: AWS bug fixed) |
| [0007](0007-distinct-tool-names-per-phase.md) | Give phase-specific signals their own tool name instead of overloading one | Accepted |
| [0008](0008-config-merge-once-in-api-layer.md) | Config merge/validation happens once, in the API layer | Accepted |
| [0009](0009-degraded-and-compliance-are-one-signal.md) | Degraded behavior and rules compliance are one reason-coded signal | Accepted |
| [0010](0010-end-of-game-scoring-and-move-classification.md) | End-of-game scoring is a deterministic engine scorecard; per-move records separate intent, outcome, and source | Accepted (design, pre-implementation) |
| [0011](0011-catalog-wide-runtime-model-access.md) | Runtimes share one role granting every catalog model; models are selected per game | Accepted |
| [0012](0012-abort-game-on-immobilized-power.md) | A game aborts when a power is immobilized for a season | Accepted |
| [0013](0013-year-window-agent-context.md) | Agent context is a window of the current game year, the last five complete years, and the power's diary | Accepted |
| [0014](0014-provider-qualified-model-identity-and-external-credentials.md) | Models are identified by `(provider, modelId)`; external provider keys stay in Secrets Manager | Accepted |
