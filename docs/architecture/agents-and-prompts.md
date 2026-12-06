# Prompts, Agents, and Tools

## Prompt design

Two layers, assembled per agent call:

**Shared rules layer** (identical across all 7 powers, static per game — cache-friendly):
- Diplomacy rules primer (movement, support, convoy, retreats, builds). Changes to its text bump
  `promptVersion` in the default game config (`v2`: SUPPORT needs the supporter to reach the
  *destination*; `v1` wrongly said the supported unit's origin). The version is stamped from the
  deployment default and logged with each game; it is never user-selectable.
- The static map adjacency text from `render_static_map()` (see [engine.md](engine.md)).
- The message-sending protocol (private vs. `PUBLIC` press).
- The output schema description (paired with enforced tool-use, not relied on alone).

**Persona layer** (per power, from `lib/agents/prompts/persona_template.md`, filled in with country
name and historical starting position — kept **structurally neutral/identical across powers** so
model comparisons aren't confounded by personality differences; see
[../adr/0002-neutral-personas.md](../adr/0002-neutral-personas.md)). A power's `additionalInstructions`
(from `GameConfig`) is appended after this neutral template — used to tune personality
deliberately for a run, or to patch a model-specific quirk. The turn Lambdas forward it per power
to the Runtime, which binds it to that game's session.

**Dynamic content** (assembled fresh every call, not in the system prompt): current round's inbox,
prior public press, `render_dynamic_state()` output. Step Functions retrieves the calling power's
private inbox plus public press from authoritative game records and injects that scoped context
into each Harness turn; agents never read DynamoDB directly. It goes in the user turn, not the
system prompt, so the system prompt stays cacheable. The orders prompt also receives the private
inbox and public press from the final negotiation round, so messages sent in that round can inform
the submitted orders even when negotiation ends early or has only one round.

**Structured output — offered tools, never parsed text.** See
[../adr/0003-forced-tool-use.md](../adr/0003-forced-tool-use.md). Every turn offers the
`submit_orders`, `send_messages`, `end_negotiation`, and `diary_entry` tools (the tool list is
static across every phase — see "per-call tool restriction" below). The Runtime does not force
`toolChoice`; a reply without a tool call is corrected in-session by the bridge. During negotiation,
`send_messages` emits press and `end_negotiation` (no-arg) is the round-local readiness signal;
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
layer on `send_messages`, and no detection logic treats an agent's bluffs or broken commitments as a
safety problem to be fixed.

## AgentCore Harness and Memory

See [../adr/0005-agentcore-harness-and-memory.md](../adr/0005-agentcore-harness-and-memory.md).
CDK provisions exactly seven Harnesses (one per power) plus one Narrator Harness. Each power
Harness uses that power's model from the stage deployment configuration and the same neutral
persona structure with its power filled in; a nation's base model or system prompt changes only
through deployment configuration and redeploy. Game creation may customize timing and budget;
`additionalInstructions` (at most 5000 characters) is appended to the neutral system prompt and
never replaces it. Harness owns the agent loop, tool execution protocol, and session context; Step Functions
owns game-phase sequencing and all business decisions.

**Private memory is mandatory.** One AgentCore Memory store with strict per-power namespaces:
- `actorId = GAME#<gameId>#POWER#<power>` — isolates a power's memory from every other power.
- `sessionId = GAME#<gameId>` — groups a power's turns within one game.
- Short-term memory retains the turn transcript for that power (prompt context, tool action, tool
  result).
- Long-term memory retains explicit strategy summaries, commitments, risks, and observations across
  sessions — never hidden chain-of-thought; agents write concise strategic notes via `diary_entry`
  instead.
- The Runtime's in-context history is a window of the current game year plus the last `memoryWindowYears` complete years (per power, default 5); the power's own
  `diary_entry` summaries from dropped years are kept as a digest (see
  [ADR 0013](../adr/0013-year-window-agent-context.md)).
- The Harness receives only its own memory namespace plus public board state and public press;
  never another power's private press, transcript, or strategy memory.

**Tool authority.** `send_messages`, `submit_orders`, `end_negotiation`, and `diary_entry` are
Harness inline intent tools. Harness cannot adjudicate, route messages, or write DynamoDB directly
— Step Functions validates recipients, persists/routes messages, validates orders-phase
candidates through pydip, writes `DIARY_ENTRY` frames verbatim
(advisory, never authoritative), and writes replay frames plus a `NEGOTIATION_READY` frame whenever
a power signals readiness.

**Message access.** Before every negotiation turn, the agent receives the preceding round's
messages from a query of replay frames for the calling power's private inbox plus public press. In
the orders phase, the same scoped query retrieves only messages from the final negotiation round.
The Harness receives these messages as turn context rather than calling a read tool itself. Later
negotiation rounds tell the model that earlier readiness signals have not caused order execution
and it should reconsider after reading new messages. A read-only `get_inbox` tool is deferred until
AgentCore Gateway is introduced (see [../deferred-work.md](../deferred-work.md)); it would have to
derive the requesting power from the Harness actor identity server-side.

**Prompt state is sent once per phase.** Each power has a persistent session, so the board and the
previous phase's order results enter its history only where they change. Both are rendered as text,
never embedded as JSON: the board lists units, supply centers, dislodged units with retreat options
and dislodged units with retreat options (unknown keys fall back to compact JSON); results cover every power, name the
supported or convoyed unit, and put the order results before the board wherever both appear. Every
prompt except the Narrator's opens with its phase (`<phase> Orders.`), which `year_window.py` uses to
date turns. The Narrator needs no header: it keeps no session history (see
[../adr/0013-year-window-agent-context.md](../adr/0013-year-window-agent-context.md)).

| Component | Negotiation R1 | Negotiation R2+ | Orders | Orders retry | Retreats | Builds | Diary | Narrator |
|---|---|---|---|---|---|---|---|---|
| Phase header | yes | yes | yes | yes | yes | yes | yes | no |
| Phase instruction | yes | yes (shorter) | yes | rejection reason | yes | yes (count, locations) | yes (what resolved, what follows) | yes (welcome or recap) |
| Message cap note | yes | yes | no | no | no | no | no | no |
| New messages (inbox) | none yet | previous round only | final negotiation round only | final negotiation round only | no | no | no | no |
| Season narration recap | yes | no | no | no | no | no | no | no |
| Order results, all powers | if diary not recorded | no | no | no | yes | if diary not recorded | yes | yes |
| Board | if diary not recorded | no | no | yes | yes | if diary not recorded | yes | yes |
| Dislodged units and retreat options | in board | no | no | in board | in board | in board | in board | in board |
| Personal Winter adjustment note | no | no | no | no | no | no | after Winter | no |
| Running game summary | no | no | no | no | no | no | no | yes |

Round 1 repeats the results and board only when that power's `DIARY_ENTRY` frame for the phase is
missing (always the case in 1901 Spring); otherwise it says they are unchanged since the diary. The
orders turn relies on the session history for both. Builds follows the same rule, except that a
retry always resends them. The system prompt (rules primer, persona, map)
and the tool definitions are identical on every call and are not part of these prompts.

Each adjudication (movement, retreats, adjustments) replaces `gameState.orderOutcomes` with its
own results, so the engine also keeps the season's earlier ones in `gameState.earlierOrderOutcomes`
(retreats and adjustments append the outgoing `orderOutcomes`; the next movement adjudication
clears it). Which results each prompt shows:

- Retreats and Builds: `orderOutcomes` only, the phase that just resolved.
- Diary after movement or retreats, and Narrator: `earlierOrderOutcomes` then `orderOutcomes`, so a
  season with retreats shows movement, then retreat results, to every power. At year end the
  Narrator also gets the Fall results ahead of the Winter adjustment.
- Diary after the Winter adjustment, and a round-1 prompt that follows it: `orderOutcomes` only,
  since the Fall results were already in the Fall diary.

**Observability.** AgentCore tracing is attached to Harness invocations for debugging/evaluation.
Traces and private memory stay separate from replay data — the replay UI reads only explicit
`Frames` records. AgentCore Memory records managed invocation context, not an exactly-once
transcript (retries can store duplicate user events; outgoing tool calls may be absent even when
the authoritative replay contains their validated effects) — treat DynamoDB `Frames` as
authoritative and use `scripts/inspect_agentcore_memory.py` for read-only diagnostics only.

**Model catalog** (`lib/config/model-catalog.json`) is hardcoded — `{provider, modelId,
displayName, inputPricePer1k, outputPricePer1k}` plus optional `apiFormat`, `additionalParams`,
`maxTokens`, `injectRules`, `billing`, and cache prices — feeding per-game model selection,
Runtime model construction, IAM, and spend tracking. No live `ListFoundationModels` calls, to
avoid mid-demo surprises from an unavailable model. `lib/config/providers.json` is the provider
registry (label, `external` flag, and the fixed `baseUrl` of each external provider);
`lib/config/catalog.py` is the one module that validates the catalog and resolves entries.
Set `deprecated: true` to retain an entry for historical games and in-flight turns while hiding it
from new-game choices and rejecting new games that select it. Replace it in the default roster
before deployment; otherwise creators must choose a replacement for each affected power.

Optional `reasoning` presets provide an ordered per-power thinking selector. Each level's
`additionalParams` is recursively merged over the entry's static base; `null` removes an inherited
key. The default must reproduce the static base. At game creation the API validates the chosen ID
and snapshots the effective parameters in `reasoningParams`; Runtime and legacy Harness calls use
that snapshot, including confirmations and retries. Old games without a snapshot keep using the
catalog's static parameters. Newly added presets in this change have not been live-validated.

**A model is identified by the `(provider, modelId)` pair.** `modelId` alone may repeat across
providers, so the pair is the key everywhere: config validation, Runtime requests
(`provider` is an additive optional field next to `modelId`), usage records, pricing, IAM, and the
SPA. A record that carries only a `modelId` (a game started before provider identity existed)
resolves only while exactly one catalog entry has that ID; otherwise it is an error rather than a
guess.

**`provider` selects the endpoint that serves the model**, set explicitly per entry:

| `provider` | `apiFormat` | Strands model | Endpoint |
| --- | --- | --- | --- |
| `bedrock-runtime` | absent / `converse_stream` | `BedrockModel` | `bedrock-runtime` Converse |
| `bedrock-runtime` | `responses` / `chat_completions` | `OpenAIResponsesModel` / `OpenAIModel` | `https://bedrock-runtime.{region}.amazonaws.com/openai/v1` |
| `bedrock-mantle` | `responses` / `chat_completions` | `OpenAIResponsesModel` / `OpenAIModel` | `bedrock-mantle` (via Strands `bedrock_mantle_config`) |
| `ollama-cloud` | `responses` (`chat_completions` only by documented exception) | `OpenAIResponsesModel` | `baseUrl` from `providers.json` |
| `huggingface` | `responses` (`chat_completions` only by documented exception) | `OpenAIResponsesModel` | `baseUrl` from `providers.json` |

Mantle serves only in-Region model IDs; cross-region inference profiles (`global.`, `us.`, `eu.`,
…) must use `bedrock-runtime`. For example, `global.openai.gpt-5.6-terra` uses `bedrock-runtime`
+ `responses`; on Mantle it returns 404. `lib/config/tests/test_model_catalog.py` enforces these
combinations. The bedrock-runtime OpenAI-compatible path mints a short-lived Bedrock bearer token
per request, because Runtime agents are cached per session and outlive one token.

**External providers (`ollama-cloud`, `huggingface`) are opt-in and send data outside AWS.** They
are disabled unless the operator supplies the `externalProviders` CDK context (see
[development.md](../development.md#external-model-providers)). A disabled provider's models are
shown disabled in the SPA and rejected by the create-game API before anything is persisted.
Catalog validation additionally requires:

- external entries declare an OpenAI `apiFormat`; `chat_completions` needs both
  `responsesIncompatibility` and `conformanceEvidence` explaining why Responses cannot be used;
- `billing` is `metered` (default; `inputPricePer1k` and `outputPricePer1k` required) or
  `subscription` (no prices; USD cost is reported as unknown, never as zero, the game's USD budget
  does not limit it, and the create-game response warns about it);
- Hugging Face model IDs are pinned to one backend as `org/model:backend`; `fastest`, `cheapest`,
  `preferred`, and `auto` routing is rejected because it can change provider between calls.

The bundled catalog includes curated Ollama Cloud entries, including Mistral Large 4
(`ollama-cloud/mistral-large-4`, Responses transport). Its token prices follow
[Ollama's published pricing](https://ollama.com/pricing): $0.70 input, $0.07 cached input, and
$2.10 output per million tokens; cache writes use the regular input rate.
New entries need live conformance before use in games:
`PYTHONPATH=lib python -m scripts.check_model_catalog --stage <stage> --models <provider>/<modelId>`
against a deployed Runtime with a provisioned key (real credentials are required; not run in CI).
Mistral's live conformance and latency checks remain pending.

**Credentials** live in Secrets Manager (`{"apiKey": "..."}`). By default the agent stack creates
`ai-diplomacy/<namespace>/<provider>` with an empty `apiKey` for the operator to fill in; an
existing secret can instead be imported by ARN. The stack never reads, logs, or templates the real
value. Only the Runtime role may read the secret
(`secretsmanager:GetSecretValue` on the exact ARN, plus `kms:Decrypt` constrained to Secrets
Manager when a customer-managed key is declared). The Runtime keeps the key in memory only, caches
it for at most five minutes, and passes it to the OpenAI client as a per-request callable, so a
rotated or revoked key takes effect without restarting a session or losing its conversation. A
401/403 refreshes the key once and retries before any output; a second rejection stops the turn
with `provider_auth_failed`. A missing, empty, or unreadable secret stops it with
`provider_not_configured`. Both degrade the turn (`PROVIDER_AUTH_FAILED` /
`PROVIDER_NOT_CONFIGURED`) and never fall back to another provider or model. Error text is fixed
and the key is redacted from logs; SDK clients retry nothing (`max_retries=0`) so throttling
(429), 5xx, and dropped streams surface as `model_unavailable` and use the existing Step
Functions retry.

**The Runtime builds its model from the catalog.** The image bundles `model-catalog.json` and the
`config` catalog module. Each Runtime request carries the game's `provider` and `modelId` (from
the resolved `GameConfig`). The Runtime binds the session's agent to that pair on first use and
rejects a different pair for the same session. `DIPLOMACY_MODEL_ID` and
`DIPLOMACY_MODEL_PROVIDER` are only the deployed default, used when a request has no `modelId`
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

**Retry telemetry.** Retry frequency is derived from the `tokenUsage` already attached to outcome
frames, not from extra frames. The Runtime wraps the model's `stream` (`call_counter.py`) and counts
each entry; `failedModelCalls = entries − usage events` is returned next to `modelInvocations`, and
the bridge adds it to the frame's `tokenUsage.failedCallCount`. What it observes: every call the
Runtime starts, including Strands-internal throttling retries and calls cancelled at the caller
deadline. What it does not: retries inside a single provider SDK stream and automatic context
summaries (excluded on purpose). A throttled call is retried in the turn
Lambda (up to 4 retries per turn), and each failed attempt, whether the Runtime reported it or not,
is added to `failedCallCount`, so recovered throttling is counted. A failure that ends the Lambda
before an outcome frame is written (retries exhausted, crash) loses the Runtime's own count; the
Catch-written `DEGRADED_EVENT` is covered separately, see `data-model.md`. Failed calls have no usage
metadata, so they are counted rather than recorded as zero-token invocations, which would create
spend records. A response without `failedModelCalls` is unmeasured, never zero.

**Call deadline.** The request's `timeoutSeconds` (minus a safety margin) arms one hard
`asyncio.timeout` that cancels the consuming task. It ends a call whose provider stream goes silent
after `HTTP 200`, and it appends nothing to the session, so the unanswered prompt stays in the
history and the retry resumes it instead of repeating it. A cooperative cancel is deliberately not
used: Strands would persist a `Cancelled by user` assistant turn that cannot be removed. Once the
model has finished its answer, the deadline moves out to a second before the caller's timeout so
only local bookkeeping can still run out of time, and a completed tool call is still returned if it
does. Otherwise the Runtime returns `stopReason: "deadline_exceeded"` (retried like
`model_unavailable`, but reported as a reached call limit) and the Agent's lock is
released for the next request. A request that finds the Agent still busy returns
`stopReason: "agent_busy"` instead (see [orchestration.md](orchestration.md)).

A tool-result continuation is appended to the history by a `BeforeInvocationEvent` hook once the
busy guard is held, after its IDs are checked against the pending calls; a busy or mismatched
request therefore leaves the history untouched. Every `toolUse` the model emits is returned to
the caller, including an unregistered tool name, so each one is answered with a tool result.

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
deploy-time error. Third-party (Marketplace) models additionally need a one-time, account-wide AWS
Marketplace subscription, made by an identity with Marketplace permissions: the runtime roles lack
`aws-marketplace:Subscribe`, so an unsubscribed model returns 403. Probe every catalog entry
against the deployed Runtime with `PYTHONPATH=lib python -m scripts.check_model_catalog --stage <stage>`.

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
  `IllegalOrderError` messages fed back as tool results).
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
