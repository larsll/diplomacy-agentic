# Prompts, Agents, and Tools

## Prompt design

Two layers, assembled per agent call:

**Shared rules layer** (identical across all 7 powers, static per game — cache-friendly):
- Diplomacy rules primer (movement, support, convoy, retreats, builds).
- The static map adjacency text from `render_static_map()` (see [engine.md](engine.md)).
- The message-sending protocol (private vs. `PUBLIC` press).
- The output schema description (paired with enforced tool-use, not relied on alone).

**Persona layer** (per power, from `lib/agents/prompts/persona_template.md`, filled in with country
name and historical starting position — kept **structurally neutral/identical across powers** so
model comparisons aren't confounded by personality differences; see
[../adr/0002-neutral-personas.md](../adr/0002-neutral-personas.md)). A power's `promptOverride`
(from `GameConfig`) is appended after this neutral template — used to tune personality
deliberately for a run, or to patch a model-specific quirk.

**Dynamic content** (assembled fresh every call, not in the system prompt): current round's inbox,
prior public press, `render_dynamic_state()` output. Step Functions retrieves the calling power's
private inbox plus public press from authoritative game records and injects that scoped context
into each Harness turn; agents never read DynamoDB directly. It goes in the user turn, not the
system prompt, so the system prompt stays cacheable.

**Structured output — enforced, not requested.** See
[../adr/0003-forced-tool-use.md](../adr/0003-forced-tool-use.md). Every turn configures the
`submit_orders`, `send_message`, `end_negotiation`, and `diary_entry` tools (the tool list is
static across every phase — see "per-call tool restriction" below). During negotiation,
`send_message` emits press and `end_negotiation` (no-arg) is the round-local readiness signal;
`submit_orders` calls during negotiation are tolerated but never persisted or executed.
Readiness is re-evaluated after each new inbox, since new information may change a power's intent.
During the orders phase, `submit_orders` becomes the required action — a separate call from any
negotiation-time readiness signal. Between adjudication and the next negotiation round,
`diary_entry` is the required action: a private `{summary, plan}` reflection on the resolved phase,
written as a `DIARY_ENTRY` frame, never shown to other powers. The diary prompt names the phase
that just resolved (Spring movement, Fall movement, or Winter adjustment, derived from the next
`gameState.phase`) and what follows it. After the Winter adjustment it adds a personal note for
the reading power: builds made, builds blocked by occupied home centers or waived, forced
disbands, or that no adjustment was needed. A malformed or unknown tool call is
a distinct, catchable failure.

**Deception between agents is expected game behavior, not a safety failure** — see
[../adr/0004-deception-is-not-a-safety-failure.md](../adr/0004-deception-is-not-a-safety-failure.md).
Outgoing messages are persisted and routed verbatim; there is no content-filtering/safety guardrail
layer on `send_message`, and no detection logic treats an agent's bluffs or broken commitments as a
safety problem to be fixed.

## AgentCore Harness and Memory

See [../adr/0005-agentcore-harness-and-memory.md](../adr/0005-agentcore-harness-and-memory.md).
CDK provisions exactly seven Harnesses (one per power) plus one Narrator Harness. Each power
Harness uses that power's model from the stage deployment configuration and the same neutral
persona structure with its power filled in; a nation's base model or system prompt changes only
through deployment configuration and redeploy. Game creation may customize timing and budget;
`promptOverride` is supplemental turn context and never replaces the deployed neutral system
prompt. Harness owns the agent loop, tool execution protocol, and session context; Step Functions
owns game-phase sequencing and all business decisions.

**Private memory is mandatory.** One AgentCore Memory store with strict per-power namespaces:
- `actorId = GAME#<gameId>#POWER#<power>` — isolates a power's memory from every other power.
- `sessionId = GAME#<gameId>` — groups a power's turns within one game.
- Short-term memory retains the turn transcript for that power (prompt context, tool action, tool
  result).
- Long-term memory retains explicit strategy summaries, commitments, risks, and observations across
  sessions — never hidden chain-of-thought; agents write concise strategic notes via `diary_entry`
  instead.
- The Harness receives only its own memory namespace plus public board state and public press;
  never another power's private press, transcript, or strategy memory.

**Tool authority.** `send_message`, `submit_orders`, `end_negotiation`, and `diary_entry` are
Harness inline intent tools. Harness cannot adjudicate, route messages, or write DynamoDB directly
— Step Functions validates recipients, persists/routes messages, validates orders-phase
candidates through pydip, writes `DIARY_ENTRY` frames verbatim
(advisory, never authoritative), and writes replay frames plus a `NEGOTIATION_READY` frame whenever
a power signals readiness.

**Message access.** Before every negotiation turn, Step Functions invokes a read-only context
Lambda that queries replay frames for the calling power's private inbox plus public press. The
Harness receives those messages as scoped turn context rather than calling a read tool itself.
Later rounds tell the model that earlier readiness signals have not caused order execution and it
should reconsider after reading new messages. A read-only `get_inbox` tool is deferred until
AgentCore Gateway is introduced (see [../deferred-work.md](../deferred-work.md)); it would have to
derive the requesting power from the Harness actor identity server-side.

**Observability.** AgentCore tracing is attached to Harness invocations for debugging/evaluation.
Traces and private memory stay separate from replay data — the replay UI reads only explicit
`Frames` records. AgentCore Memory records managed invocation context, not an exactly-once
transcript (retries can store duplicate user events; outgoing tool calls may be absent even when
the authoritative replay contains their validated effects) — treat DynamoDB `Frames` as
authoritative and use `scripts/inspect_agentcore_memory.py` for read-only diagnostics only.

### Retry measurement boundary

Runtime attempt telemetry is separate from token usage and degraded events. The Runtime
observes entry into the model's streaming invocation, assigning a fresh `invocationId` and
the actual configured `modelId`, even when that attempt fails before returning usage metadata.
The bridge persists returned attempts as `MODEL_ATTEMPT` replay frames before evaluating the
tool result or raising a retryable error. Successful corrections and exhausted retries therefore
use the same accounting path.

A logical request is one power's handler action, identified by game, power, board phase,
handler stage, and (for negotiation) round. Its identity is stable across in-session corrections
and Step Functions re-executions. Included stages are negotiation, orders, retreats, builds,
diary, and narration (`power: NARRATOR`). Each new negotiation round, phase, or handler action
starts a new request. A build turn that needs no model call creates no measured request.
Persistence-only `CONFIRMATION` requests do not invoke the model and create no attempts.
Automatic conversation-summary calls are auxiliary work, not retries of the game action, and
are excluded from these counters without changing summarization behavior.

The measured retry layers are bridge correction loops (including build-forfeiture re-asks),
observed Strands model-stream retries, and Step Functions retries when the Runtime returns
attempt telemetry. An enclosing retry is not itself an attempt: only a new observed model
invocation contributes another call. Consumers
deduplicate `invocationId`s, including repeated frames, independently of frame sequence numbers
and outcome frames. Attempt-frame persistence is best-effort: telemetry failures must not alter
the game action or spend accounting. Throttling attempts are operational telemetry only, never
new compliance or degradation events.

**Coverage limitations:** SDK/provider retries within one model stream are not separately
observable. AgentCore endpoint failures, transport reconnects, lost/invalid Runtime responses,
and unhandled Runtime crashes cannot reliably establish which model attempts occurred; no
counts are invented for them. Calls through the retained legacy Harness adapter have no attempt
telemetry. These metrics describe **observed requests and attempts**, not complete provider-side
traffic; missing telemetry can undercount retries. Old or entirely unmeasured games are
unavailable, not zero; partially measured games include only observed requests.

Each additional attempt's optional `retryReason` records the structured failure category that
triggered **that call**: `CONTENT` for invalid orders, malformed/missing required tool output,
or context-window overflow; `TECHNICAL` for typed timeout, throttling, service, or transport
failures; `UNKNOWN` when no reliable category is available. An initial call contributes no retry
regardless of a reason field. Mixed sequences retain each call's category; duplicate invocation
records never add another reason count. Older attempt frames without this field remain measured
but their additional calls appear under Unknown.

Bridge correction loops forward the content category into the next Runtime call. Within a
Runtime request, typed stream failures supply the next attempt's category. A returned
`model_unavailable` failure leaves a best-effort technical marker in the existing private agent
session for a Step Functions re-execution of the same logical request. Failures with no
restorable structured marker leave the retry reason Unknown rather than inferred from prompt
text or a repeated invocation alone. Marker persistence is bounded by the remaining response
budget so slow telemetry storage cannot turn a retryable failure into a caller timeout.

Retry frequency is an operational metric, not a model-reasoning or rules-compliance score.
Technical retry calls are shown separately from content failures and never add compliance
penalties. No model prose is parsed or classified. See
[api-and-web.md](api-and-web.md#retry-frequency-issue-120) for counter and rate definitions.

**Model catalog** (`lib/config/model-catalog.json`) is hardcoded — `{provider, modelId,
displayName, inputPricePer1k, outputPricePer1k}` plus optional `apiFormat`, `additionalParams`,
`maxTokens`, `injectRules`, and cache prices — feeding per-game model selection, Runtime model
construction, IAM, and spend tracking. No live `ListFoundationModels` calls, to avoid mid-demo
surprises from an unavailable model.

**`provider` is the Bedrock endpoint that serves the model**, set explicitly per entry:

| `provider` | `apiFormat` | Strands model | Endpoint |
| --- | --- | --- | --- |
| `bedrock-runtime` | absent / `converse_stream` | `BedrockModel` | `bedrock-runtime` Converse |
| `bedrock-runtime` | `responses` / `chat_completions` | `OpenAIResponsesModel` / `OpenAIModel` | `https://bedrock-runtime.{region}.amazonaws.com/openai/v1` |
| `bedrock-mantle` | `responses` / `chat_completions` | `OpenAIResponsesModel` / `OpenAIModel` | `bedrock-mantle` (via Strands `bedrock_mantle_config`) |

Mantle serves only in-Region model IDs; cross-region inference profiles (`global.`, `us.`, `eu.`,
…) must use `bedrock-runtime`. For example, `global.openai.gpt-5.6-terra` uses `bedrock-runtime`
+ `responses`; on Mantle it returns 404. `lib/config/tests/test_model_catalog.py` enforces these
combinations. The bedrock-runtime OpenAI-compatible path mints a short-lived Bedrock bearer token
per request, because Runtime agents are cached per session and outlive one token.

**The Runtime builds its model from the catalog.** The image bundles `model-catalog.json`. Each
Runtime request carries the game's `modelId` (from the resolved `GameConfig`). The Runtime binds
the session's agent to that model on first use and rejects a different model for the same
session. `DIPLOMACY_MODEL_ID` is only the deployed default, used when a request has no `modelId`
(e.g. the Narrator).

Optional catalog `maxTokens` is a Converse output limit applied to `BedrockModel.max_tokens`.
The retained Harness adapter forwards it as `bedrockModelConfig.maxTokens`. Both Claude
Sonnet 5 profiles use 8,192 tokens to leave room for adaptive thinking plus the tool call;
models without this field keep their provider defaults. It is not a per-game API/UI override.
Thinking counts against this output limit; a larger limit reduces truncation risk, not a
guarantee of completion within the turn timeout.

If Strands raises `MaxTokensReachedException`, the Runtime returns `stopReason: "max_tokens"`
with measured invocation usage and **no tool calls**, never a partially generated action.
The bridge accounts spend and accumulates usage before raising a retryable malformed-output
error. Existing per-stage retry limits still apply; exhaustion produces the usual
`MALFORMED_OUTPUT` degraded event rather than an opaque HTTP 500. Unrelated runtime errors
are not converted to token exhaustion.

Final successful action confirmations use a `CONFIRMATION` Runtime request: validate the pending
tool IDs and append the tool result through Strands' message-added persistence hooks without
calling the model. A repeat of the already-persisted result is a no-op. Normal corrections
and negotiation continuations still invoke the model. This prevents unused premature diary
calls between accepted orders and the actual post-adjudication diary turn.

**IAM is generated from the model catalog, not hand-maintained.** All seven national Runtimes and
the Narrator share one execution role. It grants `bedrock:InvokeModel*` for every catalog model,
`bedrock:CallWithBearerToken` + `bedrock:InvokeModel` on `project/default` when the catalog has
bedrock-runtime OpenAI-compatible models, and `bedrock-mantle:*` grants when it has Mantle models.
The grant is still an explicit, finite resource list, not `bedrock:*` on `*`. See
[ADR 0011](../adr/0011-catalog-wide-runtime-model-access.md).

**Cross-region inference profile IAM grants must wildcard the region.** Bedrock's cross-region
inference profile prefixes (`global.`, `us.`, `eu.`, `apac.`) can route the actual model invocation
to any region within that geography, not just the stack's own region — e.g. an
`eu.amazon.nova-pro-v1:0` profile deployed from `eu-central-1` was observed invoking the underlying
model in `eu-west-3`. `cdk/lib/agent-stack.ts`'s `bedrockModelResources` helper grants the
`inference-profile` resource in the stack's own region as usual, but grants the underlying
`foundation-model` resource with a region wildcard (`*`) for every cross-region-prefixed `modelId`.

**Prerequisite, not code — before first deploy:** Bedrock model access is opt-in per
account/region/model. Every catalog model must be explicitly granted access in `eu-central-1`
before anything will invoke — this surfaces as a runtime `AccessDeniedException`, not a
deploy-time error.

## Per-model reliability notes (feed Level 2 conformance fixtures)

- Anthropic Claude and Amazon Nova have the most mature, well-tested forced tool-use support on
  Bedrock — the reliability baseline.
- Meta Llama (3.1+) and Mistral Large support function calling but have historically been less
  consistent with strict schema adherence under forced tool-use.
- OpenAI-compatible models are supported via the `responses` / `chat_completions` `apiFormat`
  entries in `lib/config/model-catalog.json`, served by either endpoint (see the table above).
- **Different models fail differently under the same forced-tool-use harness.** Claude Haiku 4.5
  tends to *forget to call the tool at all* (protocol compliance — doesn't respond well to more
  specific rejection reasons, since there's no prior rejection to react to). Amazon Nova Pro
  reliably calls the tool but more often submits *factually wrong* arguments (stale board state,
  coast-suffix confusion, occupancy violations — *does* respond well to specific
  `IllegalOrderError` messages fed back via `retryReason`).
- **Negotiation message recipients accept `"ALL"` as an alias for the canonical `"PUBLIC"`
  broadcast recipient.** Models (observed with Nova Pro) commonly address the whole table as
  `"ALL"`; `lib/orchestration/negotiation_writer.py` normalizes it before validating/persisting,
  since negotiation failures have no retry loop.
- **Every turn handler must send a final success `toolResult`, not only error/retry
  `toolResult`s**, or the model's own session memory never records that its call succeeded.
  `lib/agents/harness_bridge.py`'s per-phase turn handlers send a fire-and-forget confirmation
  `toolResult` after persisting the frame, wrapped so it can never fail the handler itself.
- **A tool with empty `inputSchema.properties` (e.g. `end_negotiation`) breaks streamed
  no-argument tool calls** — Bedrock's `contentBlockDelta` never fires for that content block, so
  the accumulated `input` stays `""` and `json.loads("")` raises. Fix:
  `json.loads(tool_call["input"] or "{}")`.

See [../adr/0006-no-allowed-tools-restriction.md](../adr/0006-no-allowed-tools-restriction.md) for
why `allowedTools` belongs in the static model definition (not per-call), and how the 2026-08-29
"no tool use" regression turned out to be a now-fixed AWS-side bug, and
[../adr/0007-distinct-tool-names-per-phase.md](../adr/0007-distinct-tool-names-per-phase.md) for
why phase-specific signals get their own tool name instead of overloading `submit_orders`.
