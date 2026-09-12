# 6. `allowedTools` belongs in the static model definition, not in per-call invocations

**Status:** Accepted (updated 2026-09-12 — the AWS-side bug behind the 2026-08-29 regression has
been resolved, so the original blanket prohibition is retired)

## Context

The Harness's CFN `Tools` list is static across every phase of a game. Two distinct mechanisms can
restrict which of those inline tools a model is allowed to call:

- The **static `AllowedTools`** property on the `AWS::BedrockAgentCore::Harness` resource — set
  once at deploy time. `cdk/lib/agent-stack.ts` currently sets this to `["*"]` on every power
  Harness and the Narrator Harness.
- The **per-call `allowedTools: list[str]`** parameter on the runtime `InvokeHarness` API — a
  per-invocation override, which on 2026-08-29 looked like a cleaner way to give phase-specific
  signals distinct tool restrictions instead of distinct tool names (see
  [0007](0007-distinct-tool-names-per-phase.md)).

On 2026-08-29 we implemented and deployed the per-call `allowedTools` restriction (in
`lib/agents/harness_bridge.py`) and the very next live game failed **100% of every Harness
invocation** — every power, every phase, and the Narrator — all with
`AgentMalformedOutputError("Harness returned no tool use")`, regardless of which tool names were
passed. We reverted it the same day; the root cause was never confirmed at the time (no CloudWatch
log access).

## Resolution (2026-09-12)

That regression was a **bug on the AWS side, now fixed**. Investigation (issue #5) identified the
mechanism: Harness inline tools are exposed to `allowedTools` under a prefixed, namespaced name,
so an entry must be written as `@*/<tool_name>` rather than the bare `<tool_name>`. Passing bare
names matched nothing, so *every* tool was silently disallowed and the model had no callable tool
— which is exactly the observed "no tool use" failure. The AWS-side defect that produced the
mismatch has since been resolved; with the correct `@*/<tool_name>` format the restriction works as
documented.

## Decision

- **Use `allowedTools` in the static model/Harness definition** — i.e. the CFN `AllowedTools`
  property (or the model's tool configuration) — to constrain which inline tools a Harness exposes.
  This is the sanctioned place for a coarse tool allow-list. `cdk/lib/agent-stack.ts` now lists the
  four per-power tools (`@*/submit_orders`, `@*/send_messages`, `@*/end_negotiation`,
  `@*/diary_entry`) and the Narrator's `@*/narrate` explicitly, rather than the blanket `["*"]`.
- **Do not pass `allowedTools` per-call in `InvokeHarness`.** Even now that the server-side bug is
  fixed, per-phase tool guidance continues to go through distinct tool names (`end_negotiation`,
  `diary_entry`, `narrate`) plus prompt text — the pattern that has actually worked (see
  [0007](0007-distinct-tool-names-per-phase.md)). The per-call form remains the fragile,
  hard-to-observe path, so keep it out of `lib/agents/harness_bridge.py`.
- If a per-call `allowedTools` restriction is ever reconsidered, list entries with the `@*/<tool_name>`
  prefix (never bare names), and confirm the server-side behavior against logs before deploying
  against a live game.

## Consequences

- The 2026-08-29 blanket "do not use `allowedTools`" prohibition is retired; the only remaining
  caution is scoped to the *per-call* form.
- Phase-specific tool selection stays with distinct tool names + prompt text; the static
  `AllowedTools` property is the sanctioned home for any coarse tool allow-list.
- This is also why the log-access IAM policy was split (`docs/iam/agentic-developer-policy.json`)
  — investigating this class of failure needs `Describe*`/list log actions unconditioned by
  resource tag.
