# AI Diplomacy Demo — Implementation Plan

**Purpose:** A demo where 7 managed AI agents (one per Great Power) play the board game Diplomacy through free-form negotiation, mediated by an orchestrator, with a deterministic engine handling order adjudication. The MVP evaluates Amazon Bedrock AgentCore Harness and private AgentCore Memory while comparing standard Amazon Bedrock models; it is not a research-grade Diplomacy AI.

**Stack:** AWS CDK (TypeScript), Step Functions, Lambda, DynamoDB, Cognito, API Gateway, Amazon Bedrock AgentCore Harness + Memory, Amazon Bedrock models, `pydip` for adjudication, Cloudscape for the UI.

**Region:** `eu-central-1`.

This document is the build spec. Where a decision was made in scoping, it's stated as a decision, not a question. Anything still open is called out explicitly in §12.

---

## 1. Architecture Summary

Two separated concerns, deliberately kept apart:

- **Negotiation** — pure LLM-to-LLM communication, mediated by an orchestrator (agents never talk directly to each other; they emit `send_message` actions that the orchestrator routes). This is where model comparison happens.
- **Adjudication** — deterministic, rules-exact resolution of simultaneous orders via `pydip`. Never delegated to an LLM.

A single **Step Functions state machine** drives one game from start to resolution across seasons/years. Execution is headless and fast; the Cloudscape UI is a **replay viewer** over a persisted, frame-by-frame transcript in DynamoDB — not a live socket into an in-progress game.

```
┌─────────────┐     ┌──────────────────┐     ┌────────────────┐
│  Cloudscape │────▶│  API Gateway +    │────▶│  Step Functions │
│  (New Game, │     │  Lambda (config   │     │  state machine  │
│  Replay)    │◀────│  merge/validate)  │     │  (the game)     │
└─────────────┘     └──────────────────┘     └───────┬────────┘
                                                       │
                          ┌────────────────────────────┼─────────────────┐
                          ▼                            ▼                 ▼
                  ┌───────────────┐          ┌──────────────────┐ ┌─────────────┐
                  │ AgentCore     │          │  pydip engine     │ │ DynamoDB    │
                  │ Harness +     │          │  Lambda (tool)    │ │ (frames,    │
                  │ Memory        │          │                   │ │ config,     │
                  └───────────────┘          └──────────────────┘ │ spend)      │
                                                                   └─────────────┘
```

---

## 2. Repository Structure

```
ai-diplomacy/
├── .devcontainer/
│   ├── devcontainer.json
│   └── Dockerfile
├── .github/
│   ├── workflows/
│   │   └── pr-checks.yml          # Level 0-2 tests, lint, cdk synth + cdk-nag, cdk diff comment
│   ├── dependabot.yml
│   └── CODEOWNERS
├── cdk/
│   ├── bin/ai-diplomacy.ts
│   ├── lib/
│   │   ├── data-stack.ts          # DynamoDB tables, SSM params
│   │   ├── engine-stack.ts        # pydip Lambda (container image)
│   │   ├── agent-stack.ts         # AgentCore Harness + Memory resources
│   │   ├── orchestration-stack.ts # Step Functions state machine
│   │   ├── api-stack.ts           # API Gateway + Lambdas + Cognito
│   │   ├── web-stack.ts           # S3 + CloudFront for Cloudscape SPA
│   │   └── pipeline-stack.ts      # CDK Pipelines (CodePipeline+CodeBuild), GitHub source
│   └── test/                      # aws-cdk-lib/assertions tests (Level 1)
├── engine/                        # forked+ported pydip, wrapped for Lambda
│   ├── vendor/pydip/              # forked source (MIT — retain original LICENSE.txt + copyright notice), ported to Python 3.14
│   ├── adjudicator.py
│   ├── map_render.py              # static adjacency text + dynamic state text
│   ├── Dockerfile
│   └── tests/
│       ├── test_datc_cases.py     # Level 0 — includes the fork's own inherited DATC suite, run first
│       └── test_map_render.py     # Level 0, snapshot tests
├── agents/                        # Harness prompts, tool contracts, and test helpers
│   ├── prompts/
│   │   ├── rules_layer.md         # shared, static
│   │   └── persona_template.md    # neutral, per-power fill-in
│   ├── schema/orders.json         # tool-use schema for orders + messages
│   └── tests/
│       ├── fixtures/              # recorded cassette responses (Level 2)
│       └── test_adapters.py
├── config/
│   ├── default-game-config.json
│   ├── model-catalog.json         # hardcoded provider/model list + pricing
│   ├── game-config.schema.json    # JSON Schema for validation
│   └── tests/test_config_merge.py # Level 0
├── orchestration/
│   ├── statemachine.asl.json
│   ├── jsonata/                   # extracted expressions, unit-testable standalone
│   └── tests/
│       ├── test_jsonata_expressions.py  # Level 0
│       ├── mock-config.json             # AWS Step Functions Local mocks
│       └── test_statemachine_flow.py    # Level 1
├── api/
│   ├── create_game.py             # merge + validate + StartExecution
│   ├── get_game.py
│   ├── list_frames.py             # paginated frame reader
│   └── tests/test_api_handlers.py # Level 1, moto-backed
├── web/                           # React + Cloudscape SPA
│   ├── src/pages/NewGame.tsx
│   ├── src/pages/Replay.tsx
│   ├── src/pages/Scoreboard.tsx
│   └── src/pages/__tests__/       # React Testing Library
├── scripts/
│   └── smoke-test.sh              # Level 3, manual/scheduled only
├── .eslintrc.cjs / .prettierrc    # TS/JS lint (cdk/, web/)
├── pyproject.toml                 # ruff + mypy + pytest config (engine/, agents/, api/)
├── .pre-commit-config.yaml
├── AGENTS.md                      # tool-agnostic agent instructions, source of truth (§18)
├── CLAUDE.md                      # "@AGENTS.md" import + Claude-specific notes
├── PROGRESS.md                    # short append-only session log (§18)
└── docs/checklists/
    └── code-review.md             # shared, tool-agnostic review checklist (§15, §18)
```

---

## 3. Data Models

### 3.1 `GameConfig` (partial overrides merged onto defaults)

```json
{
  "map": "standard",
  "powers": {
    "ENGLAND": { "provider": "bedrock", "modelId": "anthropic.claude-sonnet-5", "promptOverride": null },
    "FRANCE":  { "provider": "bedrock", "modelId": "anthropic.claude-sonnet-5" },
    "GERMANY": { "provider": "bedrock", "modelId": "amazon.nova-pro" },
    "ITALY":   { "provider": "bedrock", "modelId": "amazon.nova-pro" },
    "AUSTRIA": { "provider": "bedrock", "modelId": "anthropic.claude-haiku-4-5" },
    "RUSSIA":  { "provider": "bedrock", "modelId": "anthropic.claude-haiku-4-5" },
    "TURKEY":  { "provider": "bedrock", "modelId": "anthropic.claude-haiku-4-5" }
  },
  "timing": {
    "maxNegotiationRounds": 4,
    "maxMessagesPerAgentPerRound": 8,
    "orderRetryLimit": 2,
    "modelCallTimeoutSeconds": 90,
    "negotiateOnRetreatsAndBuilds": false
  },
  "budget": {
    "maxSpendUsd": 5.00
  },
  "promptVersion": "v1"
}
```

Validation rules (JSON Schema, `config/game-config.schema.json`):
- `powers` must cover exactly the 7 standard powers. Provider/model assignments are deployment configuration and must match the stage's default configuration; per-game overrides may set only `promptOverride`.
- `maxNegotiationRounds` ∈ [1, 10], `maxMessagesPerAgentPerRound` ∈ [1, 10], `orderRetryLimit` ∈ [0, 5].
- `maxSpendUsd` > 0.

### 3.2 DynamoDB Tables

**`Games`** table:
| PK | SK | attributes |
|---|---|---|
| `GAME#<gameId>` | `META` | resolvedConfig (full, post-merge), status (`RUNNING`\|`COMPLETE`\|`BUDGET_STOPPED`), createdAt, createdBy (Cognito sub), totalSpendUsd (atomic counter) |

**`Frames`** table — the replay transcript, one item per event, in play order:
| PK | SK | attributes |
|---|---|---|
| `GAME#<gameId>` | `FRAME#00001` ... `FRAME#NNNNN` | `type`, `phase` (e.g. `1901-SPRING-NEGOTIATION-R2`), `timestamp`, `payload` |

`type` ∈ `MESSAGE`, `NEGOTIATION_READY`, `ORDER_SUBMITTED`, `RESOLUTION`, `NARRATION`, `BOARD_STATE`, `DEGRADED_EVENT`, `GUARDRAIL_INTERVENTION`, `BUDGET_STOPPED`, `ABORTED`, `ELIMINATION`, `GAME_END`.

Example payloads:
```json
// MESSAGE
{ "from": "FRANCE", "to": "ENGLAND", "body": "..." }   // to: "PUBLIC" for press

// NEGOTIATION_READY
{ "power": "FRANCE", "via": "end_negotiation" | "submit_orders" }
// Written by orchestration/negotiation_writer.py whenever a power signals it's done
// negotiating for the round, so the Replay UI/report_game.py can show readiness explicitly
// instead of inferring it from the absence of further messages.

// DEGRADED_EVENT
{ "power": "FRANCE", "reason": "ILLEGAL_ORDER" | "MALFORMED_OUTPUT" | "TIMEOUT", "fallback": "HOLD", "stage": "NEGOTIATION" | "ORDERS" | "NARRATION" | "DIARY" | "RETREATS" | "BUILDS", "detail": "..." }
// `stage` identifies which state-machine phase produced the failure (set by each
// `degraded*FrameWriter` closure in `cdk/lib/orchestration-stack.ts`), so the Replay UI can route
// the event to the tab it belongs with (negotiations/orders/narrator+diaries) instead of always
// showing it under adjudication.

// RESOLUTION
{ "phase": "1901-SPRING", "unitResults": [...], "dislodged": [...] }

// BOARD_STATE
{ "units": [...], "supplyCenters": {...} }

// NARRATION
{ "phase": "1901-SPRING", "text": "..." }

// GUARDRAIL_INTERVENTION
{ "power": "TURKEY", "reason": "INSULTS" | "VIOLENCE" | "SEXUAL" | "HATE" | "CUSTOM_WORD_FILTER", "action": "BLOCKED" | "MASKED" }

// ELIMINATION
{ "powers": ["GERMANY"] }   // one or more powers dropped to zero supply centers this turn

// GAME_END
{ "reason": "SOLO_VICTORY" | "LAST_POWER_STANDING" | "TURN_LIMIT", "winners": ["FRANCE"], "standings": [{ "power": "FRANCE", "supplyCenters": 18 }, ...] }
```

Frame numbering is monotonic per game (use a DynamoDB atomic counter or the Step Functions execution's internal step count). Replay UI queries `Frames` by `PK=GAME#<id>` sorted by `SK`, paginated — this gives message-by-message playback for free.

**`ModelPricing`** — small static table (or just bundled JSON, loaded into Lambda env/layer) mapping `modelId` → `{ inputPer1k, outputPer1k }` in USD, used for spend tracking.

**Billing mode: On-Demand for both tables.** Stated explicitly so nobody defaults to Provisioned — the frame-sequence counter is a single hot item during concurrent per-round writes (7 agents writing `MESSAGE` frames in the same round), and On-Demand sidesteps needing to reason about capacity planning at MVP scale.

**Retention: deferred to future work, not MVP.** No TTL is implemented initially — games accumulate indefinitely. Tracked explicitly in §12 as a known gap rather than an oversight; a DynamoDB native TTL attribute on `Games`/`Frames` items is a small, low-risk addition whenever it becomes a real cleanup concern.

---

## 4. Engine Integration (`pydip` — forked and ported)

**Fork, don't `pip install`.** `taparkins/pydip` is small (single package, no heavy dependencies visible, `setup.py`/`setup.cfg`, ~57 commits) but old and unmaintained against current Python — treat it as a one-time fork into your own GitHub org, not a live upstream dependency. This also gives you a place to fix anything DATC-related you find along the way without waiting on an inactive upstream.

- **License confirmed: MIT** (Copyright 2017 Aric Parkinson) — permissive, no restriction on forking, modifying, or shipping in a public repo/blog/talk. Retain the original `LICENSE.txt` and copyright notice in the fork per MIT's terms (a `NOTICE`/`THIRD_PARTY_LICENSES.md` at the repo root referencing it is sufficient). No relation to `DIPlib`/`PyDIP` (Apache 2.0, unrelated image-analysis library) as clarified previously.
- **Porting step, before anything else touches this code:** fork into `engine/vendor/pydip/`, run its own bundled `pytest` suite (it already tests against the DATC cases) under Python 3.14 as the very first action — this tells you immediately how much porting work actually exists, rather than guessing. Given the repo's small size and lack of heavy dependencies, expect this to mostly be syntax/stdlib-deprecation fixes rather than a structural rewrite, but verify rather than assume.
- Package the ported fork inside a container-image Lambda (`engine/Dockerfile`) — no networking needed, pure computation.
- `engine/adjudicator.py` exposes a single handler: given current game state (as the ported library expects it) + a dict of orders per power, run adjudication, return the resolution + new state + list of DATC-relevant events (dislodgements, bounces, retreat options).
- `engine/map_render.py` has two functions:
  - `render_static_map(map_name="standard") -> str` — adjacency graph as compact text, computed once and cached (this becomes part of the shared rules layer in the system prompt, §5).
  - `render_dynamic_state(game_state) -> str` — current units, supply center ownership, dislodged units + retreat options, as compact text for the per-round user turn.
- Validate a candidate order against the engine's legal-move check **before** accepting it from an agent — this is what powers the retry loop in §6.
- **Test first:** once ported, run the inherited DATC suite plus any additional known-tricky cases (convoy paradox, support cut, etc.) to confirm the fork behaves as expected in this environment before wiring it into Step Functions. This de-risks the single biggest correctness dependency in the whole project.
- **Supply-center ownership must be recomputed the instant a game state enters `*-WINTER-ADJUSTMENT`, not only inside `adjudicate_adjustments`.** Found live (2026-09-04): `select_adjustment_powers`/`calculate_adjustment_counts` derive each power's build eligibility from pydip's occupation-based `calculate_adjustments`, which correctly recognizes a unit that just captured a coastal supply center in Fall movement (e.g. a fleet moving into Norway). But `state["supplyCenters"]` itself only got refreshed at the very end of the builds phase, so the `gameState` embedded in the builds-phase prompt (and the persisted `WINTER-ADJUSTMENT` `BOARD_STATE` frame) still showed the power's *old* supply-center count — directly contradicting the "you have N builds" notice in the same prompt and observed causing at least one power to distrust the notice and submit an empty build order. Fix: `adjudicate_movement`/`adjudicate_retreats` now call the same ownership-recompute logic themselves whenever their result phase is `*-WINTER-ADJUSTMENT`, so `supplyCenters` is correct as soon as the state exists, not one phase later.

---

## 5. Prompt Design

Two layers, assembled per agent call:

**Shared rules layer** (identical across all 7 powers, static per game — cache-friendly):
- Diplomacy rules primer (movement, support, convoy, retreats, builds — the standard rules, not persona)
- The static map adjacency text from `render_static_map()`
- The message-sending protocol (private vs. `PUBLIC` press)
- The output schema description (paired with enforced tool-use, not relied on alone — see below)

**Persona layer** (per power, from `prompts/persona_template.md`, filled in with country name and historical starting position — **kept structurally neutral/identical across powers** so model comparisons aren't confounded by personality differences). `promptOverride` on a given power (from `GameConfig`) is appended after this neutral template — used either to tune personality deliberately for a specific run, or to patch a model-specific quirk (e.g. "do not attempt convoys through non-adjacent sea zones").

**Dynamic content** (assembled fresh every call, not in the system prompt): current round's inbox, prior public press, `render_dynamic_state()` output. Step Functions retrieves the calling power's private inbox plus public press from authoritative game records and injects that scoped context into each Harness turn; agents never read DynamoDB directly. It goes in the user turn, not the system prompt, so the system prompt stays cacheable.

**Structured output — enforced, not requested.** Configure the AgentCore Harness with the `submit_orders`, `send_message`, `end_negotiation`, and `diary_entry` tools for every turn (the CFN `Tools` list is static across every phase — there is no per-phase tool filtering at the resource level, see §6). During negotiation, `send_message` emits press and `end_negotiation` (no-arg) is the round-local readiness signal; `submit_orders` calls during negotiation are tolerated (some models call it out of habit) but never persisted or executed either way. Readiness is re-evaluated after each new inbox because new information may change a power's intent. During the orders phase, `submit_orders` becomes the required action — a separate call from any negotiation-time readiness signal. Between adjudication and the next round of negotiation, `diary_entry` is the required action: it captures a private `{summary, plan}` reflection on the resolved phase, written as a `DIARY_ENTRY` frame and never shown to other powers. A malformed or unknown tool call is a distinct, catchable failure — not something to regex out of prose.

### 5.1 Guardrails — tuned for negotiation, not generic content moderation

Apply a Bedrock Guardrail to the `send_message` content specifically (agent-to-agent negotiation text), attached via `guardrailIdentifier`/`guardrailVersion` on the Converse call. The tuning here needs to be deliberate, because Diplomacy's fiction is built on threats of war, betrayal, and invasion — a Guardrail configured with default/strict settings will fight the game itself:

- **Violence filter: set low/off, or scoped narrowly.** "I will attack your fleet in the North Sea" and "prepare for war if you cross into Burgundy" are the entire point of the game and must not be blocked as violent content. This is the filter most likely to cause false positives here and needs the most deliberate tuning down.
- **Hate speech / sexual content filters: keep at standard/strict.** No legitimate reason for either to appear in-game negotiation.
- **Insults filter: medium.** Tough, adversarial negotiation language ("your alliance with Turkey is a mistake you'll regret") should pass; explicit personal profanity/abuse should not. This is the filter that most directly maps to the instruction "tough language is fine, no explicit profanities."
- Consider a small custom **word filter** for explicit profanity as a belt-and-suspenders layer alongside the content filter, since word-level filters are more predictable than a content classifier for this specific, narrow requirement.
- **Log interventions as their own frame type** (`GUARDRAIL_INTERVENTION`, alongside `from`/`to`/reason) rather than silently dropping or rewriting the message — consistent with how `DEGRADED_EVENT` makes model misbehavior visible in the replay rather than hiding it. This also gives you a second, useful signal distinct from rules-compliance: "did this model try to say something it shouldn't," which is a legitimate axis for the model comparison you're running.
- Apply the Guardrail on the way out (agent-generated content) — no need to re-apply on the way in, since inbound messages were already filtered when they were generated by their sender.

---

## 6. AgentCore Harness and Memory

The MVP uses **AgentCore Harness** as the managed agent loop. Harness model and system-prompt configuration are static, so CDK provisions exactly seven Harnesses, one for each standard power. Each Harness uses that power's model from the stage deployment configuration, receives the same neutral persona structure with its power filled in, and exposes the same inline tools. Step Functions selects the Harness by power and supplies dynamic board/press context for each turn. A nation's base model or system prompt changes only through deployment configuration and redeploy. Game creation may customize timing and budget; `promptOverride` is supplemental turn context and never replaces the deployed neutral system prompt. Harness owns the agent loop, tool execution protocol, and session context; Step Functions owns game-phase sequencing and all business decisions.

**Private memory is mandatory.** Create one AgentCore Memory store with strict per-power namespaces:

- `actorId = GAME#<gameId>#POWER#<power>` is passed at Harness invocation time and isolates a power's memory from every other power.
- `sessionId = GAME#<gameId>` is passed at Harness invocation time and groups its turns within one game.
- Short-term memory retains the turn transcript for that power: prompt context, tool action, and returned tool payload.
- Long-term memory retains explicit strategy summaries, commitments, risks, and observations across sessions. It must never contain hidden chain-of-thought; agents write concise, intentional strategic notes instead, captured via the `diary_entry` tool (below) rather than inferred from raw transcript.
- The Harness receives only its own memory namespace plus public board state and public press. It never receives another power's private press, transcript, or strategy memory.

The current direct `bedrock-runtime` adapter and prompt builder remain useful reference/test code while the Harness interface is evaluated, but are not the MVP execution path. Do not add further Step Functions wiring to that Lambda.

**Tool authority:** Configure `send_message`, `submit_orders`, `end_negotiation`, and `diary_entry` as Harness inline intent tools. `send_message` returns a proposed `{to, body}` message; `end_negotiation` (no-arg) signals a power is done negotiating for the round; `submit_orders` returns candidate orders; `diary_entry` returns a private `{summary, plan}` reflection. A negotiation-time `end_negotiation` (or, tolerated, `submit_orders`) call signals readiness for that round but does not execute or preserve any orders for adjudication — `submit_orders` must be called again, separately, once the real orders phase begins. Harness cannot adjudicate, route messages, or write DynamoDB. Step Functions validates recipients, applies the outgoing-message guardrail, persists/routes messages, validates orders-phase candidates through pydip, writes `DIARY_ENTRY` frames verbatim (no validation needed — it is advisory, never authoritative), and writes replay frames plus a `NEGOTIATION_READY` frame whenever a power signals readiness. A controlled pydip Lambda remains the only order-validation and adjudication authority.

**Per-call tool restriction (`allowedTools`) does not work reliably — do not use it.** The runtime `InvokeHarness` API accepts a per-call `allowedTools: list[str]` param that its docstring describes as overriding the harness's static `Tools` list for one invocation, which looked like a cleaner alternative to distinct no-op tool names for phase-specific restriction. Tried and deployed once (2026-08-29): every single Harness invocation across every power, every phase, and the Narrator immediately started returning zero tool-use blocks (`AgentMalformedOutputError("Harness returned no tool use")`), regardless of which tool names were passed. Reverted the same day. Root cause unconfirmed (no CloudWatch log access at the time); phase-specific tool guidance goes through distinct tool names (`end_negotiation`, `diary_entry`, `narrate`) plus prompt text only.

`diary_entry` is currently only offered/persisted during the dedicated `DiaryPhase`, not during negotiation rounds — `negotiation_writer.py` ignores it there rather than persisting it. Live validation (`smoke-20260827T205709Z`) caught a model wanting exactly this mid-negotiation: GERMANY hallucinated a nonexistent `file_operations`/`create` tool to write a private strategic-analysis scratchpad to `/tmp/diplomacy_round3.txt` instead of using a real tool, correctly rejected and degraded (fallback SKIP). If this recurs, consider offering `diary_entry` during negotiation too rather than only post-adjudication.


**Message access:** Before every negotiation turn, Step Functions invokes a read-only context Lambda that queries replay frames for the calling power's private inbox plus public press. The Harness receives those messages as scoped turn context rather than calling a read tool itself. On later rounds, the prompt states that earlier readiness signals have not caused order execution and that the power should reconsider after reading its new messages. A read-only `get_inbox` tool is deferred until AgentCore Gateway is introduced; it must derive the requesting power from the Harness actor identity server-side and may never accept another power as an input.

**Observability:** attach AgentCore tracing to Harness invocations for debugging and evaluation. Keep traces and private memory separate from replay data. The replay UI reads only explicit `Frames` records.

**Memory inspection and semantics:** AgentCore Memory records managed invocation context, not an exactly-once game transcript. Live validation showed that retrying a Harness call can store duplicate user events, and outgoing tool calls may be absent even when the authoritative replay contains their validated effects. Signed assistant reasoning records can also appear in the managed store; expose their event and structural metadata for observability, but do not copy private reasoning or opaque signatures into replay. Use `scripts/inspect_agentcore_memory.py` for read-only diagnostics, and continue to treat DynamoDB `Frames` as authoritative.

Model catalog (`config/model-catalog.json`) is hardcoded — a curated list of `{provider, modelId, displayName, inputPricePer1k, outputPricePer1k}`. It feeds deployment-time national Harness assignment and the spend-tracking table. No live `ListFoundationModels` calls — avoids mid-demo surprises from an unavailable model.

**IAM scoping generated from deployment configuration, not hand-maintained.** Each national Harness execution role must authorize only its configured `modelId`; CDK derives all seven roles from the stage default configuration. The shared Memory store receives dynamic actor/session IDs only at invocation time. A `cdk-nag` finding for broad model access is a signal this generation step is missing, not something to suppress.

**Cross-region inference profile IAM grants must wildcard the region.** Bedrock's cross-region inference profile prefixes (`global.`, `us.`, `eu.`, `apac.`) can route the actual model invocation to *any* region within that geography, not just the stack's own deployment region — e.g. an `eu.amazon.nova-pro-v1:0` profile deployed from `eu-central-1` was observed invoking the underlying foundation model in `eu-west-3`. An IAM policy that grants the `foundation-model` resource only in the stack's own region will intermittently `AccessDeniedException` depending on which region Bedrock happens to route to that call. The fix (`cdk/lib/agent-stack.ts`'s `bedrockModelResources` helper): for every cross-region-prefixed `modelId`, grant the `inference-profile` resource in the stack's own region/account as usual, but grant the underlying `foundation-model` resource with a region wildcard (`*`), not the stack's region.

**Prerequisite, not code — do this before first deploy:** Bedrock model access is opt-in per account/region/model. Every model in the catalog must be explicitly granted access (console or `PutModelInvocationLoggingConfiguration`-adjacent access request flow) for `eu-central-1` before anything will invoke — this doesn't surface as a CDK/deploy-time error, it surfaces as `AccessDeniedException` at runtime, which is a bad way to discover it mid-demo. Worth a short checklist item in the repo README, and ideally a one-time verification script that calls each catalog model with a trivial prompt and reports which ones 403.

**Known tool-use reliability considerations across the catalog** — capture them through Harness conformance fixtures in Level 2 (§13):
- Anthropic Claude and Amazon Nova have the most mature, well-tested forced tool-use support on Bedrock — treat these as the reliability baseline.
- Meta Llama (3.1+) and Mistral Large support function calling but have historically been less consistent with strict schema adherence than Claude/Nova, particularly under forced (not just offered) tool-use.
- Mantle support is deferred from MVP. Add it only when the AWS SDK publishes a compatible service model, after per-model forced-tool-use conformance tests pass.
- **Different models fail differently under the same forced-tool-use harness, and the failure mode matters for how to respond.** Live comparison (`smoke-novapro-*` vs. the earlier Haiku baseline) found Claude Haiku 4.5 mostly *forgot to call `submit_orders` at all* (a schema/protocol-compliance issue, largely unaffected by clearer error text since there's no prior rejection to react to), while Amazon Nova Pro reliably calls the tool but more often submits factually wrong orders — stale board state, coast-suffix naming confusion (e.g. `"St. Petersburg South Coast"`), and supply-center occupancy violations (a grounding/reasoning issue, which *does* respond to more specific rejection reasons on retry — see `engine/adjudicator.py`'s per-condition `IllegalOrderError` messages below). Live testing under sustained load also surfaced repeated `"Harness returned no tool use"` degraded events piling up late-game for a single power (RUSSIA/TURKEY in one Nova Pro run) — not yet root-caused; worth checking whether it's context growth, a specific board state, or throttling before assuming it's model-inherent.
- **Illegal-order rejection messages should be specific enough to change the model's next attempt, not just "this is illegal."** `engine/adjudicator.py`'s movement/retreat/adjustment validators pre-check the most common, most explainable failure conditions before falling through to pydip's bare `assert`s, so the `retryReason` fed back into the next Harness turn names the actual problem: which of the power's units really exist and where (unit-not-found), the real neighbor list for a rejected MOVE/SUPPORT destination, which of the two SUPPORT legs failed (supported unit vs. supporting unit unreachable), why a BUILD target is invalid (not owned / not home / already occupied), and an order type submitted in the wrong phase (e.g. `DISBAND` during movement). This is deliberately layered *in addition to*, not instead of, the existing generic fallback — any remaining pydip-side edge case still gets caught and reported, just less precisely.
- **Negotiation message recipients: accept `"ALL"` as an alias for the canonical `"PUBLIC"` broadcast recipient**, not a rejected value. Models (observed with Nova Pro) commonly address the whole table as `"ALL"`; `orchestration/negotiation_writer.py` normalizes it to `"PUBLIC"` before validating and persisting, since negotiation failures have no retry loop (a single bad `send_message` call previously skipped the power's entire negotiation turn).
- **Every turn handler must send a final success `toolResult`, not only error/retry `toolResult`s.** Found live (2026-09-04): `negotiation_turn_handler`/`orders_turn_handler`/`retreats_turn_handler`/`builds_turn_handler` in `agents/harness_bridge.py` only replayed a `toolResult` back to the Harness on the invalid/illegal-order retry path; on success they persisted the frame and returned immediately, so the model's own session memory never recorded that its call actually succeeded. Fixed by sending one more fire-and-forget `toolResult` turn (status `"success"`, e.g. "Orders accepted and applied.") after persisting the frame, via `_send_confirmation`/`_uniform_success_results` — wrapped in `contextlib.suppress(AgentTimeoutError, AgentMalformedOutputError)` since the real work is already done and this confirmation must never fail the handler.
- **Every `sfn.Map` `itemSelector` field must be explicitly re-listed in the following `LambdaInvoke`'s `payload`, or it silently never reaches the Lambda.** Found live (2026-09-04): `orchestration-stack.ts`'s `BuildTurns` Map computed `requiredCount`/`availableBuildLocations` correctly per power, but `InvokeBuildTurn`'s payload omitted both fields, so `agents/harness_bridge.py`'s `builds_turn_handler` always saw them as `None` (no error, no `DEGRADED_EVENT` — just a vague fallback prompt) and several powers forfeited builds they were actually entitled to.

---

## 7. Step Functions State Machine

**Workflow type: Standard**, not Express. Decided explicitly — Standard gives visual execution history (genuinely useful for demoing "here's what actually happened") and exactly-once semantics, both of which matter more here than Express's lower per-execution cost, given games are long-running (many phases, many model calls) rather than high-frequency. Billing is per-state-transition, factor this into the cost estimate in §8.

Execution input = the fully resolved `GameConfig` (post-merge, post-validation — merging/validation happens in the API Lambda, **not** in the state machine).

High-level flow, one iteration per season/phase:

```
StartGame (init board via pydip, write initial BOARD_STATE frame)
  → Loop over phases [1901-SPRING, 1901-FALL, 1902-SPRING, ...] until game-end condition:
        → NegotiationRounds (Map state, up to $.timing.maxNegotiationRounds):
          → Round N: Map over 7 powers (concurrent) → load scoped inbox/public press → invoke AgentCore Harness → write MESSAGE frames and return round-local readiness
          → Choice: all powers signaled ready in this round OR round == maxNegotiationRounds → exit loop; otherwise increment the round and deliver newly received messages
      → OrdersPhase: Map over 7 powers (concurrent):
          → invoke AgentCore Harness (submit_orders, forced tool-use)
          → Validate order against engine
          → Choice: valid → accept | invalid → retry (up to $.timing.orderRetryLimit) → still invalid → DEGRADED_EVENT + fallback HOLD
          → Catch: AgentTimeoutError → DEGRADED_EVENT (reason=TIMEOUT) + fallback HOLD
      → AdjudicateOrders (pydip Lambda) → write RESOLUTION + BOARD_STATE frames
      → DiaryPhase: Map over 7 powers (concurrent) → invoke AgentCore Harness (`diary_entry`, best-effort) → write `DIARY_ENTRY` frames. A timeout or malformed call is a DEGRADED_EVENT (fallback SKIP — a missed diary entry never blocks the game, unlike a missed order). Implemented as the current terminal state while the turn/season loop below is still being built; it runs once per movement phase today rather than looping back into the next round of negotiation.
      → NarrateResolution (narrator model call, see §7.2) → write NARRATION frame
      → RetreatsPhase (if any dislodged units): single decision pass per affected power, no multi-round negotiation (per $.timing.negotiateOnRetreatsAndBuilds, default false) — same retry/degraded handling as OrdersPhase. **Implemented** (Milestone 6): `RETREAT`/`DISBAND` order types and `engine/adjudicator.py`'s `adjudicate_retreats`/`select_retreat_powers`/`validate_retreat_orders` are wired into the state machine's `RetreatsPhase` Map subphase.
      → BuildsPhase (Winter): same pattern, single pass. **Implemented** (Milestone 6): `BUILD`/`DISBAND` order types and `adjudicate_adjustments`/`select_adjustment_powers`/`validate_adjustment_orders` are wired into `BuildsPhase`. Each power's prompt is given `availableBuildLocations` (the specific unoccupied home supply centers it may build at, with ARMY/FLEET-eligible location strings, including divided-coast disambiguation) rather than just a build count, so agents aren't left guessing which of their home centers are actually free. If a power has builds available but submits none, a one-time `ConfirmBuildForfeiture` re-ask ("are you sure?") fires before the forfeiture is accepted, reusing the existing retry-loop infrastructure via a `buildConfirmed` flag rather than counting against `orderRetryLimit`.
      → CheckSpend: read running totalSpendUsd from Games table → Choice: over $.budget.maxSpendUsd → BUDGET_STOPPED frame + end execution
      → CheckWinCondition: a power controls 18+ of 34 supply centers (SOLO_VICTORY), OR only one power still holds any supply centers after eliminations (LAST_POWER_STANDING), OR the configurable max-turn cutoff is reached with no outright winner (TURN_LIMIT — the power(s) tied for the most supply centers win; ties are a joint/draw result) → GAME_END frame with `reason`, `winners`, and the full final `standings`. **Implemented** (Milestone 6): after each Winter Adjustments phase (the only point supply-center ownership changes), `SelectActivePowers` (`engine/adjudicator.py`) drops any power now holding zero supply centers from `$.harnesses` for every later phase this game (negotiation, orders, diary — narrator is unaffected, since it never targets a specific power) and writes an `ELIMINATION` frame; if that leaves exactly one power, `CheckWinCondition` ends the game immediately as `LAST_POWER_STANDING` rather than waiting for the turn limit. `ComputeStandings` ranks all seven original powers by final supply-center count for the `GAME_END` frame regardless of which condition ended the game.
```

### 7.0 Decision (2026-09-03): chained per-phase executions replace the single-execution loop above

**Superseded:** the "Loop over phases... until game-end condition" single-execution model described
above. Live `dev` games confirmed X-Ray traces reaching several thousand spans per execution —
unusable for debugging a specific phase. Root cause: one Step Functions execution accumulating
every state transition across every negotiation round, every power, every phase, for the entire
game (`maxGameTurns` years).

**New decision:** each **phase** of a turn is its own Step Functions execution, chained via a
`states:startExecution` task at the end of one phase's execution instead of an in-execution
`.next()` transition. Phase boundaries (matching the existing Choice-state cut points in
`orchestration-stack.ts`): `NEGOTIATION` (the full internal multi-round Map stays one execution —
its own span count is bounded by `maxNegotiationRounds`, no further splitting needed) → `ORDERS` →
`RESOLUTION_NARRATION` (adjudicate + narrator) → `RETREATS` (conditional) → `BUILDS` (conditional,
Winter only) → `DIARY` → win-condition check, which either starts the next year's `NEGOTIATION`
execution or writes `GAME_END` and stops the chain.

- **Execution input carries only `gameId`, `phase`, `year`, `season`** (per-power model/harness
  identity is deterministic from `gameId`'s resolved config, not passed) — everything else
  (`gameState`, `harnesses` active-power list, `turnState.turn`, `narrativeSummary`) is read from
  and written back to the `Games` table's `META` item, not threaded through execution input. This
  is what actually shrinks each trace, not just the execution boundary itself.
- Each phase-boundary Lambda that currently reads `$.gameState`/`$.harnesses` etc. from state input
  gains a DynamoDB read at the top of the execution instead; each phase-boundary write (resolution
  frames, eliminations, narrative summary) gains a corresponding `Games` table update.
- `keep per-power Harnesses` — reconfirmed 2026-09-03. AgentCore Memory and per-power IAM scoping
  (§6) are unaffected by this change; only the Step Functions execution model changes.
- Not yet implemented — this is a recorded decision pending the `orchestration-stack.ts` rewrite.
  Rewrite proceeds phase-by-phase (start with `NEGOTIATION`→`ORDERS` boundary) so each cut is
  jest/synth/smoke-tested independently rather than as one large untestable change.

### 7.1 Throttling vs. degradation — two different failure classes, handled at two different layers

These were previously conflated under one retry mechanism. They need to be separate:

- **Throttling (`ThrottlingException`/HTTP 429 from Bedrock)** is an infrastructure-level, transient condition — it says nothing about model quality and must **never** count toward the compliance/degradation metric. Handle it with a native Step Functions **`Retry`** block on every model-invoking Task state (`ErrorEquals: ["Bedrock.ThrottlingException", "States.Timeout"]` for the throttling case specifically, `IntervalSeconds`, `BackoffRate`, `MaxAttempts` — e.g. 2s/2.0/4). This retry is silent and doesn't write a `DEGRADED_EVENT` frame.
- **Model-quality failures** (illegal order, malformed tool call, genuine timeout after the throttling retries are exhausted) are the existing business-level `Catch` → retry-with-correction → `DEGRADED_EVENT` + fallback-to-hold path from §7 above. These *do* count toward the compliance metric.
- Practically: the `Retry` block sits closer to the Task state (handles the transient AWS-side condition first), and only an error that survives it reaches the `Catch` block that drives the degraded-event logic. Getting this ordering right is what keeps a busy provider from being wrongly logged as "this model can't follow instructions."

### 7.2 Narrator agent (restored to MVP, not a stretch goal)

A lightweight additional model call after each `AdjudicateOrders` step: given the structured `RESOLUTION` payload (unit results, dislodgements, bounces), generate a short natural-language news-bulletin summary for that phase. Written as its own `NARRATION` frame type, shown inline in the Replay view. Cheap (one call per phase, not per power, not per round), and it's the single biggest lever for making the plain frame log watchable in a live demo rather than reading like a structured log. Use a single fixed, cheap standard Bedrock model for this role; it is not part of the model comparison.

**Implemented** (Milestone 6, movement phase only): a single, dedicated `NARRATOR` AgentCore Harness
(not per-power, not part of the deployment's per-game model catalog; always the fixed
`global.anthropic.claude-haiku-4-5-20251001-v1:0`) is invoked once after `WriteResolutionFrames` with
that phase's `orderResults` plus a running `$.narrativeSummary` string threaded through Step Functions
state (seeded empty at game start). Its forced `narrate` tool returns `{bulletin, summary}`; `bulletin`
is written as the `NARRATION` frame payload and `summary` replaces `$.narrativeSummary` for the next
call, so the narrator effectively maintains a rolling recap of the game so far without relying on
AgentCore Memory for continuity. A timeout or malformed call is a `DEGRADED_EVENT` (fallback `SKIP` —
same as the diary phase, never blocks the game) and leaves `$.narrativeSummary` unchanged. Not yet
extended to the retreats/builds resolution points, only the main movement phase per the original scope
above.

Implementation notes:
- Use **JSONata** expressions against `$states.input` / `$states.result` for all Choice/Map conditions — this is what makes the timing config genuinely data-driven instead of hardcoded into the ASL.
- Every model-invoking Task state gets both a `Retry` block (throttling, §7.1) and a `Catch` for `AgentTimeoutError`/`AgentMalformedOutputError` routing to the degraded-event + hold path, plus a `TimeoutSeconds` set from `$.timing.modelCallTimeoutSeconds`.
- Spend tracking: the Harness-invocation accounting handler writes token usage back to `Games.totalSpendUsd` via atomic `UpdateItem` (`ADD totalSpendUsd :cost`) immediately after each agent turn, using the static pricing table — don't defer this to end-of-round, so the budget check is always reading a current number.
- Frame sequence numbers: maintain a simple atomic counter item (`GAME#<id>` / `SEQ`) in the `Games` table. Single-frame writes increment it by one; multi-message turns reserve a contiguous range with one atomic `UpdateItem ADD` and use `BatchWriteItem` for the corresponding frames. This avoids hot-path per-message counter contention while preserving unique, monotonically ordered `FRAME#NNNNN` keys under concurrent Map writes.
- **Abort control:** expose `StopExecution` via a small API Lambda (`POST /games/{gameId}/abort`, §8) and a corresponding button in the Cloudscape Replay/live-status view, so a misbehaving or runaway game can be killed manually during a live demo rather than waiting it out. On abort, write a final `ABORTED` frame so the transcript reflects it was a manual stop, not a natural game end.

---

## 8. API Layer

- `POST /games` (`api/create_game.py`): fetch default config from SSM, deep-merge with the partial `GameConfig` body, validate against `game-config.schema.json`, **run the pre-flight cost estimate** (below), write `Games` META item, `StartExecution` on the state machine with the resolved config as input, return `gameId`.
- `GET /games/{gameId}`: return META item (status, resolved config, spend so far).
- `GET /games/{gameId}/frames?cursor=...`: paginated frame reader, used by the replay viewer.
- `GET /games`: list games (for a game history view).
- `POST /games/{gameId}/abort`: calls `StopExecution` on the game's state machine execution; writes an `ABORTED` frame. Manual operator control for a live demo — cheap insurance against a stuck loop, runaway cost, or an agent doing something you'd rather stop mid-game.
- All routes behind a Cognito User Pool authorizer.
- **CORS:** API Gateway needs an explicit CORS configuration (allowed origin = the CloudFront/custom domain serving the Cloudscape SPA, allowed headers including the Cognito auth header) — set this up in `api-stack.ts` from the start rather than discovering it as the first bug when wiring up the UI.

**Pre-flight cost estimate (in `create_game`, before `StartExecution`):** using the resolved `GameConfig`'s power roster and timing settings, plus rough token estimates per phase (negotiation rounds × 7 powers × avg tokens, orders × 7, retreats/builds as needed) and the static pricing table, compute an estimated cost range for the game. If `budget.maxSpendUsd` is unrealistically low for the chosen roster (game would almost certainly hit `BUDGET_STOPPED` immediately) or suspiciously high relative to the actual expected cost, return a warning in the `create_game` response rather than silently proceeding — the UI can surface this as a confirmation step ("this configuration is estimated to cost ~$X–Y, continue?") rather than a hard block, keeping it lightweight.

---

## 9. Cognito

- One User Pool, **admin-created users only** (no self-signup) — appropriate for an internal demo.
- App client for the Cloudscape SPA (Authorization Code + PKCE via Hosted UI, or a simple email/password form calling `InitiateAuth` directly — either is fine, Hosted UI is less code).
- Skip Identity Pool unless/until the SPA needs to call AWS services directly instead of going through the API Gateway — start without it.
- If using Hosted UI with a custom domain (§10), configure the Cognito domain accordingly so the login flow doesn't bounce through the default `*.auth.eu-central-1.amazoncognito.com` domain.

---

## 10. Cloudscape UI

Three pages, minimum:

1. **New Game** — form mirroring `GameConfig`: a table/cards picker per power (provider + model dropdown from `model-catalog.json`), a settings panel for `timing` fields, a budget field, and the cost-estimate confirmation from §8. Only shows overrides the user actually sets (Cloudscape `Form` + `ColumnLayout` + `Table`); submits partial JSON to `POST /games`.
2. **Replay** — message-by-message playback over `GET /games/{id}/frames`: play/pause/step/speed controls, a running log panel (messages, orders, resolutions, and `NARRATION` frames in order), a `DEGRADED_EVENT` frame renders as a visible badge/alert inline (e.g. Cloudscape `StatusIndicator` in `warning` state) tied to the offending power, an **Abort** button calling `POST /games/{id}/abort` while a game is `RUNNING`. Board state panel updates on `BOARD_STATE` frames (start with a structured table of units/supply-centers per power — a graphical map is a stretch goal, not MVP).
3. **Scoreboard** — per game (or aggregated across games by model): supply-center trajectory per power, and the compliance metric from `DEGRADED_EVENT` counts (illegal order / malformed output / timeout, broken out — throttling retries per §7.1 are explicitly excluded from this count). This is both "who's winning" and "who's rules-compliant," per the agreed MVP metrics.

### 10.1 Custom Domain

CDK wiring for a custom domain on both the SPA and the API:

- **Route53 + ACM**: a hosted zone (existing or created) and an ACM certificate (must be issued in `us-east-1` specifically for CloudFront regardless of the stack's primary region, since CloudFront only accepts certs from that region — a common CDK gotcha worth calling out explicitly).
- **CloudFront**: attach the custom domain + certificate to the distribution serving the Cloudscape SPA (`web-stack.ts`), with a Route53 `ARecord`/`AaaaRecord` alias pointing at it.
- **API Gateway**: a regional custom domain name (`eu-central-1` cert this time, separate from the CloudFront one) mapped to the API, with its own Route53 alias record — e.g. `app.yourdomain.tld` for the SPA, `api.yourdomain.tld` for the API.
- This needs an actual domain name and either an existing Route53 hosted zone or a decision to create one — supply the domain via CDK context/stage config (`dev` can run on default CloudFront/API Gateway domains without any of this; reserve the custom domain for the `demo` stage) rather than making it universal from day one.

---

## 11. Build Order (suggested milestones for Claude Code)

0. **Bootstrap — human-only manual steps (§18.7) + agent workflow setup (§18)**, done *before* any of the milestones below. Nothing in Milestones 1–9 is safe to hand to an agent until the repo, scoped tokens, `cdk bootstrap`, and `AGENTS.md` exist — this is genuinely first, not a formality.
1. **Engine fork, port, and validation** — fork `taparkins/pydip` into `engine/vendor/pydip/`, run its inherited pytest/DATC suite under Python 3.14 to scope the actual porting work, fix what's found, then extend with the wrapper (`adjudicator.py`, `map_render.py`) and additional DATC smoke tests — standalone, no AWS yet.
2. **CDK skeleton** — empty stacks (`data-stack`, `engine-stack`, `agent-stack`, `orchestration-stack`, `api-stack`, `web-stack`), deployable end-to-end with placeholder Lambdas, to prove the plumbing before adding logic.
3. **Data layer** — `Games`/`Frames` tables, `model-catalog.json`, `default-game-config.json`, JSON Schema validation, `create_game` Lambda (merge + validate + `StartExecution` against a stub state machine).
4. **AgentCore foundation** — prove AgentCore Harness + Memory in a sandbox: create the seven national Harness configurations from the stage deployment defaults, create a shared private memory store, invoke a forced tool action with dynamic actor/session IDs, and verify per-power memory isolation. Do not proceed until the exact supported CDK/IaC path and runtime APIs are validated.
5. **Prompt and tool assembly** — port the rules layer, neutral persona template, override injection, dynamic pydip state rendering, and forced-tool contracts into Harness configuration.
6. **State machine** — build phase by phase: negotiation rounds through Harness → orders + retry/degraded → adjudication → retreats/builds → spend check → win condition. Test each phase in isolation (Step Functions local testing / targeted executions) before chaining.
7. **Cognito + API Gateway wiring.**
8. **Cloudscape SPA** — New Game form first (unblocks manual end-to-end testing), then Replay, then Scoreboard.
9. **End-to-end run** — one full game, small negotiation-round cap, cheap models, to validate the whole pipeline before scaling up model variety/rounds.

---

## 12. Explicitly Open / Deferred (not blocking MVP)

- Graphical map rendering in Replay (structured table view is MVP; SVG/graphic map is a stretch goal).
- Live/streaming replay of an in-progress game (AppSync/WebSocket) — MVP is post-hoc replay only.
- "Alliance durability" / "betrayal" metrics — deferred; MVP scoreboard is win progress + rules-compliance only, per the agreed scope.
- Prompt caching optimization — apply once cost/latency is measured, not upfront.
- Multiple map variants beyond `standard`.
- Cross-account/multi-tenant concerns — this is a single-account internal demo.
- **Data retention / TTL on `Games` and `Frames` items** — deliberately deferred, not an oversight. No cleanup mechanism ships in MVP; revisit with a DynamoDB native TTL attribute once retention becomes an actual concern rather than a hypothetical one.
- AgentCore Gateway and Identity are deferred. Harness + Memory and the `send_message` / `submit_orders` inline intent tools are MVP requirements. Add Gateway when an agent-initiated, read-only `get_inbox` refresh or another safely scoped service tool becomes necessary.
- **Per-round message cap not surfaced to the model** — `orchestration/negotiation_writer.py` hard-rejects (fallback `SKIP`) any negotiation turn where a power's `send_message` calls exceed `maxMessagesPerAgentPerRound`, but the harness prompt doesn't tell the model that limit. Observed in a smoke test (`dev`, game `smoke-20260828T153006Z`) with `maxMessagesPerAgentPerRound: 2`: 5 of 7 powers exceeded it and were skipped as `MALFORMED_OUTPUT` degraded events. Deferred; not fixed now.
- **`cdk deploy`/`cdk synth` always builds both `dev` and `demo` stages, even for a single-stack target** — `cdk/bin/ai-diplomacy.ts` unconditionally instantiates both `AiDiplomacyStage`s, so e.g. `cdk deploy dev/Agent` still synths `demo`'s stacks too. Combined with `bundlePythonDependencies` defaulting to `true`, this means every deploy Docker-bundles all 6 Python Lambda layers per stage (12 total), which dominates synth time (observed ~95s for a single-stack deploy). Fix by adding a deploy-time prefix/context flag (e.g. `-c stage=dev`) so `bin/ai-diplomacy.ts` only instantiates the requested stage, and/or exposing a fast-iteration context flag to skip Docker bundling outside of real deploys. Deferred; not fixed now.

---

## 13. Testing Strategy

Layered pyramid, heaviest at the bottom. The layering exists because the system deliberately separates deterministic logic (engine, config, prompt assembly, orchestration control-flow) from the parts that call live models — the former is fully testable without AWS credentials or spend, and should be the bulk of the suite.

**Level 0 — pure logic, fully local, no AWS, no Docker. Run on every commit / pre-commit.**
- `engine/tests/test_datc_cases.py` — the DATC test cases (convoy paradox, support cut, retreats, etc.) as fixed input→expected-output pairs against the `pydip` wrapper. The single most important suite in the repo; this is the game's ground truth.
- `engine/tests/test_map_render.py` — snapshot tests for `render_static_map` / `render_dynamic_state` against stored fixtures. Catches accidental format drift in what agents actually see.
- `config/tests/test_config_merge.py` — battery of partial `GameConfig` overrides (valid, invalid, edge cases like `maxNegotiationRounds: 0`) against the deep-merge + JSON Schema validation logic.
- `orchestration/jsonata/` + `orchestration/tests/test_jsonata_expressions.py` — every Choice/Map condition extracted as a standalone string and tested against sample `$states.input` shapes with a JSONata library directly, before it's embedded in the ASL. Cheapest place to catch a wrong path expression.

**Level 1 — AWS-shaped but mocked/local. Run on every commit.**
- `api/tests/test_api_handlers.py` — `moto` for a fully in-memory DynamoDB; real `boto3` calls in the handlers, no network, no cost.
- `cdk/test/` — `aws-cdk-lib/assertions` (`Template.fromStack(...)`) against synthesized CloudFormation: table key schemas, IAM least-privilege, presence of `Catch` blocks on Task states. Runs as part of `cdk synth`, catches infra regressions before any real deploy.
- `orchestration/tests/test_statemachine_flow.py` — **AWS Step Functions Local** (Docker image `amazon/aws-stepfunctions-local`) running the real ASL with `mock-config.json` supplying canned/sequenced Task responses (e.g. two validation failures then a success) to deterministically exercise the retry → degraded-event → hold path and the budget Choice branch. Needs Docker, not AWS credentials.

**Level 2 — AgentCore Harness and Memory, deterministic where possible. Run on every commit.**
- `agents/tests/fixtures/` — Harness request/response fixtures for successful tool calls, malformed tool calls, timeouts, and private-memory isolation.
- `agents/tests/test_adapters.py` — validates the reusable prompt/tool contract. AgentCore sandbox integration tests verify Harness tool invocation and that one power cannot retrieve another power's memory.

**Level 3 — live smoke test. NOT run on every commit — manual or scheduled only.**
- `scripts/smoke-test.sh` — one real deployed execution against a dev/sandbox stage: cheapest catalog models, `maxNegotiationRounds: 1`, a small `maxSpendUsd` cap. Asserts the resulting `Frames` sequence is structurally sane end-to-end (frame types in order, a `GAME_END` frame exists). Costs real money; gated in a separate, non-default CI job.

**Level 4 — provider conformance canary. Scheduled, not per-commit.**
- A small job sending one fixed prompt to every model in `model-catalog.json`, asserting the tool call still parses. This catches a provider silently changing tool-call format; it is a canary, not a deployment gate.

**UI:**
- `web/src/pages/__tests__/` — React Testing Library against Cloudscape components with mocked API responses, fully local.
- A Playwright/Cypress pass against a real dev stage is a reasonable stretch goal, not MVP.

**In CI, practically:** two jobs. A fast one (Levels 0–2, every push, no real AWS credentials needed) and a slow/manual one (Levels 3–4, needs real credentials and budget, run pre-release or on a schedule — see §17).

---

## 14. Development Environment — Devcontainer

Given the mix of CDK (TypeScript), Lambda code (Python), a container-image Lambda (`pydip`), Step Functions Local, and `moto` — a devcontainer keeps this reproducible and gives an agentic coding tool (Claude Code) a consistent, sandboxed place to run bash, tests, and `cdk synth` without touching the host machine.

`.devcontainer/devcontainer.json` should provide:
- **Node LTS** (CDK CLI, `aws-cdk-lib`, the React/Cloudscape web app)
- **Python 3.14** (engine/, agents/, api/ — supported by AWS Lambda on Amazon Linux 2023)
- **Docker-in-Docker feature** — required for the `pydip` container-image Lambda build, Step Functions Local, and `moto`'s Docker-backed extras
- **AWS CLI v2 + CDK CLI**, plus a mounted (not baked-in) `~/.aws` for credentials — never bake credentials into the image
- Create a repository-local `.venv` with Python 3.14 during setup and install all Python packages into it. Never install project packages into the system interpreter, the devcontainer image's global site-packages, or a user site.
- Activate `.venv`, then run Python tooling directly (`pytest`, `ruff`, `mypy`, `pre-commit`, `pip`); VS Code terminals activate the selected workspace environment automatically. JavaScript tooling (`eslint`, `prettier`) remains managed by npm.
- VS Code extensions list: Python, ESLint, Prettier, AWS Toolkit, CDK snippets, GitHub Pull Requests — this fits your existing WSL + VS Code + Dev Containers workflow directly, this project's devcontainer just points at GitHub instead of Azure DevOps as the source remote.

**Network egress for agentic use:** since Claude Code will have bash access inside this container, consider restricting outbound network to what's actually needed — package registries (npm, PyPI), AWS endpoints, and Bedrock — rather than leaving it wide open. This is a standard hardening step for any devcontainer an agent drives autonomously, independent of anything specific to this project.

**`CLAUDE.md` at the repo root** should capture, tersely: the architecture summary (§1), the "do not drift from these" list (§13 in the original doc — key design decisions), how to run each test level, and the one-line command for `cdk synth` / `cdk diff`. This is what keeps a Claude Code session grounded across many separate invocations without re-deriving context each time.

**Git/GitHub identity does not survive container rebuilds.** `~/.gitconfig` and `gh`'s auth state live under `$HOME`, which is only mounted persistently for `.aws` and bash history (see `devcontainer.json` `mounts`); a rebuild wipes `git config --global user.*` and `gh auth login` state. Known gap, not fixed for now — re-run both after each rebuild, or add persistent mounts for them later if this becomes a recurring friction point.

---

## 15. Linting, Formatting, and Code Review Rules

**Python** (`engine/`, `agents/`, `api/`):
- Python 3.14 is the single supported development, CI, and Lambda runtime.
- All Python dependencies live in the repository-local `.venv`, which is ignored by git. Activate `.venv`, then invoke `pip`, `pytest`, `ruff`, and `mypy` directly; do not use global `pip`, `pip --user`, or globally installed Python tools.
- `ruff` for linting (fast, replaces flake8 + isort + several plugins in one tool)
- `black` for formatting (or `ruff format`, now equivalent — pick one, don't run both)
- `mypy` for type checking — worth being strict here specifically because `GameConfig` and `Frame` payloads flow through many layers; catching a shape mismatch at type-check time is cheaper than at a Step Functions failure three phases into a game.

**TypeScript** (`cdk/`, `web/`):
- `eslint` (`@typescript-eslint` + the CDK-specific plugin if you want it) + `prettier`.

**Infrastructure-specific:**
- **`cdk-nag`** — run as part of `cdk synth` in CI, applying AWS Solutions or well-architected rule packs against every stack. This is the single highest-leverage linting addition for a CDK project: it catches things generic linters can't (overly broad IAM, missing encryption, public S3 buckets) before a stack is ever deployed. Treat findings as build-breaking for anything touching Cognito, DynamoDB, or the API Gateway authorizer; suppress with an explicit, commented justification for anything deliberately out of scope for a demo (e.g. no WAF).

**Pre-commit hooks** (`.pre-commit-config.yaml`): `ruff`, `black`/`ruff format`, `mypy` (on changed files), `eslint`/`prettier`, plus the full Level 0 test suite — all fast enough to run on every commit locally, catching issues before they ever reach CI.

**Code review, given Claude Code is doing a meaningful share of the implementation:** rather than relying on prose review comments alone, define a `/code-review` custom skill or slash command (matching the pattern already in use for `/qa-gate-review`) that checks a fixed list before any PR is considered done:
- Every new Task state in the ASL has a `Catch` and a `TimeoutSeconds`.
- Every DynamoDB write that should be atomic (spend counter, frame sequence) actually uses `UpdateItem`/`ADD`, not a read-modify-write.
- No adapter code parses model output from free text where forced tool-use was specified.
- `cdk-nag` findings are either resolved or have an explicit, justified suppression.
- New config fields are reflected in `game-config.schema.json` and the default config, not just consumed ad hoc.

This turns code review into something checkable rather than purely a matter of the reviewer's attention — useful in general, and particularly useful when a fair share of the diffs are agent-authored.

---

## 16. Build: Locally vs. Pipeline

**Stage parameterization (required for the pipeline in §16 to actually promote anything):** `cdk/bin/ai-diplomacy.ts` defines explicit `dev` and `demo` stage instantiations of the app's stacks — same account/region (`eu-central-1`) is fine for this project's scale, distinguished by a stack-name suffix/prefix and stage-specific config (e.g. `dev` uses default CloudFront/API Gateway domains and a low `maxSpendUsd` ceiling on anything run there; `demo` uses the custom domain from §10.1 and Cognito users provisioned for actual demo attendees). Pass the stage name down through CDK context so each stack can branch on it rather than duplicating stack definitions.

**Local (inner loop, inside the devcontainer):**
- All of Level 0–2 testing, `cdk synth`, `cdk diff`, `cdk-nag` checks — fast, free, no shared-state risk.
- `cdk deploy` to a **personal/sandbox stack** (suffix stack names with a developer identifier, e.g. `AiDiplomacy-lars-dev`) for iterating against real AWS services (actually invoking Bedrock, actually running Step Functions) without affecting a shared environment.
- This is also where Claude Code should be doing the bulk of its iteration — fast feedback, no pipeline round-trip, no risk to a shared demo environment.

**Split responsibility between GitHub and AWS — don't duplicate the same job in both places:**

**GitHub owns PR-time feedback (fast, cheap, no deploy credentials):**
- `.github/workflows/pr-checks.yml` (GitHub Actions) runs on every PR: Level 0–2 tests, lint (`ruff`/`black`/`mypy`, `eslint`/`prettier`), `cdk synth` + `cdk-nag`, and a `cdk diff` posted as a PR comment for human review of infra changes before merge.
- This workflow needs **no deploy permissions** — at most a read-only AWS role via GitHub's native OIDC provider (no stored access keys) if `cdk diff` needs to compare against a real deployed stack; otherwise it can run entirely against synthesized templates with no AWS calls at all.
- Branch protection requires this workflow to pass before merge. Add `CODEOWNERS` and Dependabot (`.github/dependabot.yml`) here too — both are naturally GitHub-native and add little value pushed into the AWS side.
- This is the tier that should catch almost everything, since it's the cheapest and fastest feedback loop — the AWS-side pipeline below should feel like a formality by the time it runs, not where problems are first discovered.

**AWS CodePipeline + CodeBuild owns deployment orchestration (runs after merge to `main`):**
- Use the **CDK Pipelines** construct library (`aws-cdk-lib/pipelines`), not a hand-rolled `aws-codepipeline` construct — it's a self-mutating CodePipeline (the pipeline redeploys itself when its own definition changes) purpose-built for exactly this "CodePipeline + CodeBuild, sourced from GitHub" shape, and needs far less boilerplate than assembling `CodePipeline`/`CodeBuildAction` by hand.
- Source: `CodePipelineSource.connection(...)` via a **CodeStar Connection** (the GitHub App-based integration) — no GitHub PAT or webhook secret to manage or rotate.
- Don't blindly trust that GitHub Actions already gated this: the CodeBuild synth/test stage should **independently re-run** Level 0–1 tests + `cdk synth` + `cdk-nag` before deploying anything, since a push to `main` could in principle bypass PR checks (admin merge, direct push) — belt and suspenders, not redundant busywork.
- Pipeline stages: `Build&Test` (CodeBuild: Level 0–1 tests, synth, `cdk-nag`) → deploy to `dev` → `SmokeTest` (CodeBuild running `scripts/smoke-test.sh`, Level 3 — small/cheap config, tiny `maxSpendUsd`) → **manual approval action** → deploy to `demo`.
- The manual approval gate before `demo` matters specifically because a deploy can change the model roster or config defaults that cost real money the moment someone runs a game afterward — don't let that go out unattended.
- Level 4 (provider conformance canary) runs on its own **EventBridge-scheduled** CodeBuild project, independent of the deploy pipeline, and only alerts (e.g. via SNS) — it shouldn't gate a deploy.
- Cognito user creation for the `demo` stage is a manual or pipeline-scripted step (a small CodeBuild action calling `AdminCreateUser`), not exposed via self-signup — consistent with §9.

---

## 17. Key Design Decisions to Preserve (do not silently drift from these)

- Adjudication is **never** delegated to an LLM — `pydip` is the sole source of truth for legality and resolution.
- Persona prompts are **structurally neutral** across powers by default, so model comparisons aren't confounded by personality. Deviating from this (e.g. giving one power a distinct personality) should be an explicit, logged `promptOverride`, not a baked-in default.
- Config merge/validation happens **once, in the API layer**, before the state machine starts — the state machine consumes a fully-resolved config and never merges anything mid-execution.
- "Degraded" and "rules-compliant" are the **same underlying signal** (reason-coded), not two separate metrics.
- Orders and messages are extracted via **forced tool-use**, never parsed from free text.
- AgentCore Harness + Memory are the MVP agent execution and persistence layer. Memory is private by `gameId` and power; `pydip`, Step Functions state, and replay frames remain authoritative game records.
- **Deception between agents is the game, not a bug.** An agent bluffing, misleading, or breaking a stated commitment to another agent is expected, in-fiction behavior central to Diplomacy — it must never be treated as a prompt-injection vulnerability, a safety failure, or something to "fix" via prompt tuning. The Guardrail in §5.1 and the degraded-event logic in §7.1 exist to catch tone/format/rules problems, not strategic dishonesty between powers.
- Bedrock cross-region inference profile IAM grants (§6) must wildcard the underlying `foundation-model` region for every cross-region prefix (`global.`, `us.`, `eu.`, `apac.`), not just `global.` — see §6 for the observed `eu.`-profile-routes-outside-its-own-region failure.

---

## 18. Agentic Development Workflow

**This is Milestone 0 (§11) — run before any code milestone, not a process afterthought.** An agent's context resets between sessions; the only things that actually persist are what's committed to the repo (git history, issues, plain files) and whatever a specific tool's proprietary memory feature retains. The design principle throughout this section: treat the repo itself as the only durable memory, and treat any tool-specific memory feature (Claude Code's auto-memory, Copilot's session state) as a nice-to-have accelerant, never a dependency — this is what keeps the workflow genuinely agnostic between Claude Code, Copilot, or anything else.

### 18.1 Instruction file — `AGENTS.md`, not a tool-specific file

`AGENTS.md` at the repo root is the current cross-tool convention — read natively by Copilot, Cursor, Codex, and most other coding agents. Claude Code's native support for it is inconsistently reported as of mid-2026, so the safe approach that works regardless: put everything in `AGENTS.md`, and add a one-line `CLAUDE.md` that imports it. Keep the root file to ~20–30 lines — pointers to this plan and to `docs/checklists/`, not restated documentation; padding it with duplicated prose measurably hurts agent performance.

```markdown
# AGENTS.md

## Project
AI Diplomacy demo — 7 LLM agents play Diplomacy via AWS CDK, Step Functions, Bedrock.
Full spec: ai-diplomacy-implementation-plan.md (this repo's docs/ or root).

## Build & test
- CDK: cd cdk && npm install && npm test && npx cdk synth
- Python setup: `python3.14 -m venv .venv`, activate it, then `pip install -r requirements-dev.txt`
- Python (Level 0-1, no AWS creds needed): `PYTHONPATH=lib pytest engine/ lib/agents/ lib/api/ lib/config/ lib/orchestration/`
- Step Functions Local + moto tests need Docker — see orchestration/tests/README.md

## Before marking any task done
- Cite passing test output for the specific test file(s) named in the task's acceptance criteria.
- Run docs/checklists/code-review.md against your own diff before opening a PR.

## Rules that must not be silently changed
See "Key Design Decisions to Preserve" in the implementation plan. Most important:
adjudication is never delegated to an LLM; personas stay neutral across powers by default;
config merges happen once, in the API layer; degraded/compliance is one signal, not two;
tool-use is forced, never parsed from free text.

## Do not touch without explicit human approval
- .github/workflows/, repo Settings, branch protection.
- cdk/lib/pipeline-stack.ts changes affecting the `demo` stage.
```

```markdown
# CLAUDE.md
@AGENTS.md

Claude-specific: run the /code-review command (.claude/commands/code-review.md,
mirrors docs/checklists/code-review.md) before opening a PR.
```

### 18.2 Task tracking — GitHub Issues + a Project board

Genuinely agnostic since any CLI-driven agent reaches GitHub via `gh` or a GitHub MCP server, and GitHub's own Copilot Coding Agent is driven by issue assignment natively. Turn §11's milestone list into one issue per milestone, broken into checkbox sub-tasks sized to fit a single agent session (roughly: one issue → one PR → one CI run). A Kanban Project board (Todo / In Progress / Review / Done) gives a human the same view without opening a terminal.

### 18.3 Definition of done — ties to §13, not to the agent's own say-so

Agents are prone to reporting a task complete based on the code looking plausible, not on verified execution. Every issue's acceptance criteria should name the specific test file(s) from §13 that must pass, and the PR-checks workflow (§16) is what actually enforces this — not the agent's own claim. Example: the `pydip` port task's acceptance criteria is "the inherited DATC pytest suite passes from `.venv` under Python 3.14, output shown in the PR" — independently checkable, not "porting is complete."

### 18.4 Commit and session discipline

Small, frequent, logically-scoped commits referencing the issue number are what let *any* future session — same tool or different — resume exactly where things left off from `git log`, the current diff, and the linked issue alone. Add a short append-only `PROGRESS.md` at the root, updated at the end of each session — not a duplicate of the issues, but a place for the "why" that doesn't fit a commit message (a design tradeoff made mid-session, a workaround, something to revisit). It's the fastest thing for a cold-start session to skim before diving into git log or issues.

### 18.5 Shared checklists as plain markdown, not tool-specific commands

Keep the `/code-review` checklist's actual content in `docs/checklists/code-review.md` (from §15), referenced from `AGENTS.md`. Claude Code can wrap it in a slash command (`.claude/commands/code-review.md`) as a thin convenience layer; Copilot or anything else just gets pointed at the same file. One source of truth, optional thin tool-specific entry points.

### 18.6 Credential boundaries for agent-driven work

- **Devcontainer AWS credentials** are scoped to a role/user limited to the `dev`/sandbox stack's resources — an agent iterating locally should structurally be unable to touch the `demo` stage or run up cost beyond a small ceiling, mirroring the per-game spend guardrail applied to the build process itself.
- **The GitHub token an agent authenticates with should be scoped to exactly this one repository** (§18.7 below), with write access to code/issues/PRs but explicitly *not* to repo Settings, Secrets, or Actions-write — an agent should never be able to alter its own CI gates or repo security settings.

### 18.7 Manual Bootstrap Steps (human-only — do these before Milestone 1)

These specifically require a human identity, account-level judgment, or a one-time interactive handshake — none of them should be delegated to an agent, and several fail silently or confusingly at a much later point if skipped rather than erroring immediately:

1. **Create the GitHub repository itself.** Not delegated — this is the human decision of where the project lives and under which account/org.
2. **Set branch protection on `main`**: require PR review, require the `pr-checks.yml` status check to pass, disallow force-push and direct pushes. Done with your own admin-level access, not the agent's scoped token.
3. **Mint a fine-grained GitHub Personal Access Token, scoped to exactly this one repository** — this is the direct answer to "agents can work in the single repo only." Grant the minimum the agent actually needs: Contents (read/write), Issues (read/write), Pull requests (read/write), Actions (**read-only**), Metadata (read, mandatory). Explicitly withhold Administration, Secrets, and Actions-write — an agent should never be able to modify its own CI checks or repo settings. Set an explicit expiry (fine-grained PATs support up to a year) and put the rotation date somewhere you'll actually see it. This is the credential Claude Code, Copilot CLI, or any CLI-driven agent authenticates with (`gh auth login --with-token`) inside the devcontainer.
   - Note: if you instead use GitHub's own **Copilot Coding Agent** (cloud-run, driven by issue assignment) rather than a local CLI agent, its access is scoped by the repository installation itself, not a PAT you mint — a different but equally single-repo-scoped mechanism.
4. **Run `cdk bootstrap`** for the AWS account/region (`eu-central-1`) — one-time, with your own elevated credentials, not the agent's sandbox role. Creates the CDKToolkit stack, the S3 asset staging bucket, and the ECR repository the container-image (pydip engine) Lambda needs. Every `cdk deploy` afterward, agent-run or not, depends on this having already happened.
5. **Create the scoped AWS IAM role/user for agent-driven sandbox deploys** (§18.6), limited to the `dev` stack's resources, and mount its credentials into the devcontainer (`~/.aws`, never baked into the image, never committed).
6. **Authorize the CodeStar Connection** from AWS to GitHub. CDK can create the `Connection` resource, but it comes up `PENDING` — a human has to go into the AWS Console (Developer Tools → Settings → Connections) and complete the GitHub OAuth handshake once. This step cannot be automated or handed to an agent; it requires your actual GitHub identity authorizing AWS's GitHub App.
7. **Request/enable Bedrock model access** for every model in `model-catalog.json`, in `eu-central-1`, via the AWS console — per §6, this is per-account/region/model and doesn't surface as a deploy-time error if missed, only as a confusing runtime `AccessDeniedException`.
8. **If using the custom domain (§10.1):** confirm domain ownership and either delegate DNS to a new Route53 hosted zone or confirm an existing one — inherently a registrar/human action.
9. **Create the actual Cognito user(s)** for yourself and any demo attendees (`AdminCreateUser`) — no self-signup, per §9.
10. **Add yourself (and any other reviewers) to `CODEOWNERS`** and as required PR reviewers on the branch protection rule — a human-identity decision, not a placeholder to fill in later.

None of these are individually large, but several — `cdk bootstrap`, the CodeStar authorization, Bedrock model access — fail in confusing, late-discovered ways if skipped rather than erroring up front. They're also, not coincidentally, exactly the actions that require a human's actual identity and judgment rather than a credential an agent could hold — a reasonable dividing line to keep in mind as the project grows past this initial list.
