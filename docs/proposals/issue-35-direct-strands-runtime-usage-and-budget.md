# Proposal: Direct Strands Runtime Usage, Spend, and Budget Enforcement

Issue: #35, "Collect real token usage + actual cost per Harness invocation, and enforce/expose spend"

## Decision summary

Replace AgentCore Harness invocation with direct AgentCore Runtime invocation of one
containerized Strands application. Deploy the same image as eight isolated Runtime
resources: one for each power and one narrator. Preserve the Harness session lifecycle:
Runtime session IDs select cached Strands agents, AgentCore Memory persists their conversation
history, inline tool calls return to Lambda, and subsequent tool results continue the same
session. Lambda turn handlers remain the authority for context, tool-result feedback, pydip
validation, frame persistence, retries, degradation, and spend accounting.

AgentCore Memory and container-local Strands state preserve conversation continuity only; they
are never game-state authorities. Current game state, message routing, order legality, and
adjudication remain authoritative in Frames, DynamoDB, and pydip.

The Runtime migration is necessary because Harness telemetry is incomplete in practice. PR #62
tried to consume Harness stream metadata, but it cannot reliably account for all calls. Direct
Strands instrumentation gives the application a stable place to capture every underlying model
invocation.

## Export evidence

On 2026-09-20, a deployed England Harness was exported with:

```text
agentcore export harness \
  --arn <England Harness ARN> \
  --target-agent-name DiplomacyTurnAgent \
  --build Container \
  --json
```

The generated application is a valid starting artifact, not a drop-in replacement:

- it uses `BedrockAgentCoreApp`, Strands, and a container Dockerfile suitable for AgentCore
  Runtime;
- it embeds the England prompt and map in `main.py`, so prompt and role configuration must be
  parameterized before it can serve all eight resources;
- it creates the session-keyed agent cache and Memory session manager required to preserve the
  existing Harness conversation lifecycle;
- its generated inline-tool collection is empty, so the Diplomacy capture tools must be
  implemented explicitly;
- `EXPORT_NOTES.md` confirms the static allowed-tool set was applied at generation time and
  requires `uv lock` before the container can be built.

The exported source, its reviewed `EXPORT_NOTES.md`, Dockerfile, and lockfile become the
versioned source artifact. `agentcore deploy` must not be used: CDK owns deployment.

## Invariants

- `pydip` remains the sole authority for order legality and adjudication.
- Messages and orders remain extracted only through forced structured tools; free text is never
  parsed into game actions.
- The Runtime cannot write Frames, update Games, submit orders to pydip, or mutate game state.
- A Runtime instance may be restarted or scaled without losing conversation continuity because
  AgentCore Memory restores its per-game/per-power session.
- Each power retains isolation through a dedicated Runtime resource, execution role, model
  configuration, prompt/persona configuration, and invocation identity.
- Usage from every model call in one logical turn is recorded once, including initial attempts,
  re-asks, corrections, confirmations, and calls ending in degradation.
- A Step Functions retry cannot charge a logical turn twice.

## Target boundary

```text
Step Functions
  -> existing Lambda turn handler
      -> reconstruct prompt/context from game state and Frames
      -> InvokeAgentRuntime
            -> session-backed Strands agent
              -> inline tools returned to the caller before local execution
              -> exact per-model-call telemetry
      -> pydip validation and correction feedback
      -> existing outcome Frame with aggregated usage
      -> idempotent Games.totalSpendUsd update
```

### Runtime request and response contract

Define versioned, typed JSON contracts in the new Runtime package. The Lambda must validate the
response before passing it to existing handler logic.

The request contains:

- a schema version and stable logical-turn ID;
- Harness-compatible `messages`, including authoritative context and tool-result feedback;
- a declared stage and role for defensive validation and observability.
- the same per-game/per-power actor identity used to isolate Memory.

The response contains:

- normalized tool calls: `{id, name, input}`;
- optional diagnostic text that is never parsed as an action;
- one record for each underlying model call, with model ID, input/output/cache token counts,
  latency, and an invocation ID;
- a typed error envelope for protocol-level failures.

The response is regular JSON (`application/json`), not the Harness event stream. The Lambda
uses `bedrock-agentcore:InvokeAgentRuntime`, preserves a per-game/per-power runtime session ID
for tracing, and treats it as an identifier rather than authoritative conversation storage.

### Strands application

Adapt the export rather than preserving its generated behavior verbatim:

1. Replace the embedded England system prompt with per-resource prompt configuration. Reuse the
   repository's rules, persona, narrator, map, and action-schema sources rather than maintaining
   an exported copy.
2. Preserve the exported session-keyed agent cache, summarizing conversation manager, and
  AgentCore Memory session manager.
3. Implement inline Strands tools for `send_messages`, `end_negotiation`, `submit_orders`,
  `diary_entry`, and `narrate`. Their schemas remain sourced from the existing action JSON.
  Stop before local execution and return the model's raw tool-use ID, name, and input to Lambda,
  matching Harness behavior.
4. Require the relevant tool for each stage through the Strands configuration and validate tool
   names and inputs again in Lambda. A failed/missing tool call follows the existing correction
   and degradation behavior.
5. Instrument the model wrapper around every Bedrock call. Capture token and latency values at
   this level so the result does not depend on optional service stream metadata.
6. Pin generated dependencies in `pyproject.toml`, generate `uv.lock`, and retain the generated
   Dockerfile only after its build path, non-root user, and dependency resolution are reviewed.

## Infrastructure migration

Replace Harness definitions in `cdk/lib/agent-stack.ts` with one container image asset and eight
AgentCore Runtime resources. The image is shared; configuration and permissions are not.

For each power Runtime and the narrator Runtime:

- assign a distinct execution role with only its configured Bedrock model permissions, logging,
  tracing, and any required Mantle permissions;
- configure its prompt/persona, tool set, model ID, API format, and model-specific additional
  parameters from the existing catalog/configuration sources;
- expose its Runtime ARN to orchestration; and
- grant access to the shared AgentCore Memory resource used for isolated per-game/per-power
  conversation sessions.

Update `cdk/lib/orchestration-stack.ts` to pass Runtime ARNs, grant only
`bedrock-agentcore:InvokeAgentRuntime` to turn Lambdas, and remove `InvokeHarness` after the new
path is verified. Keep all Lambda and Step Functions timeouts below their owning task limits.

The existing model catalog remains the single model configuration source. The Runtime deployment
must preserve API-format-specific settings such as `additionalModelRequestFields.thinking` and
`output_config.effort` for Claude-compatible models; it must not flatten or reinterpret those
objects.

## Bridge and turn behavior

Replace the client portion of `lib/agents/harness_bridge/` with a Runtime client. Once migration
tests pass, rename the package and handler paths to Runtime terminology. Keep the phase-specific
turn modules and their public Step Functions input/output contracts stable where possible.

The Runtime client will:

- serialize the typed request and decode JSON response bytes from `InvokeAgentRuntime`;
- map throttling, service timeout, malformed output, and transport failures to the current typed
  adapter errors;
- normalize tool calls to the current `{id, name, input}` shape so validation modules continue
  to work;
- preserve Harness-style correction and confirmation turns in the Runtime-held session; and
  and
- add every response's model-call telemetry to a logical-turn accumulator.

The handler owns the accumulator through validation and confirmation. It emits the aggregate only
after the final confirmation attempt, so confirmation spend is included without allowing a failed
confirmation to overwrite an accepted outcome. Partial accumulated usage is attached to the
resulting degraded frame when an invocation fails after prior calls consumed tokens.

## Usage, pricing, and idempotency

Add a `usage` field to exactly one existing outcome frame per logical turn. Do not add a
`USAGE_REPORTED` frame type. The field contains the stable logical-turn ID, totals, invocation
breakdown, pricing assumptions, model IDs, latency, and computed USD cost.

Frame anchors are stage-specific:

- orders, retreats, and builds: `ORDER_SUBMITTED` or `DEGRADED_EVENT`;
- negotiation: the final `MESSAGE` or `NEGOTIATION_READY` frame produced by the turn;
- narrator and diary: their existing output frame or `DEGRADED_EVENT`.

Cost calculation occurs in the Lambda accounting module, using `Decimal` and catalog pricing.
Cache-read and cache-write prices are modeled only where the catalog has authoritative rates;
otherwise the recorded assumptions explicitly state the documented fallback. Never estimate
usage from a heuristic.

Use a stable logical-turn ID derived from game ID, phase, stage, power/role, and negotiation
round. Persist an idempotency record and atomically update `Games.totalSpendUsd` only if that ID
has not been accounted for. The implementation must use DynamoDB conditional/transactional
semantics rather than read-modify-write. This protects against Lambda, Step Functions, and
network retries.

`GET /games/{id}` derives total, by-power, by-phase, and invocation aggregates from embedded
usage without double counting logical-turn IDs. The web API types and replay/live views render
the same data.

## Budget stop

Add a spend-check Lambda/state after each completed orchestration stage, after the parallel work
for that stage has joined. It reads the resolved `budget.maxSpendUsd` and accumulated total,
then either continues or atomically transitions the game to `BUDGET_STOPPED`, writes the existing
`BUDGET_STOPPED` frame, and ends the state machine cleanly.

Checking at stage boundaries prevents a new model stage from starting after the budget threshold
is reached while allowing already-running parallel calls to finish and be accounted for. The UI
and API distinguish a budget stop from an error, abort, or natural game end.

## Documentation

Create a new ADR that supersedes the Harness/Memory aspects of ADRs 0005 through 0007 while
retaining their pydip and forced-tool-use decisions. Update architecture, data-model, API/web,
deployment, and operational-debugging documentation. Remove or deprecate Harness-only scripts
and terminology after the Runtime path is live.

## Delivery sequence

1. Add the exported application as a tracked Runtime package, remove generated stateful behavior,
   define contracts, and test the entrypoint locally.
2. Implement capture-only tools, prompt/model configuration, and direct model telemetry with
   unit tests.
3. Add the Runtime client and migrate one handler behind contract tests, then migrate all turn
   handlers while preserving validation and degraded-event behavior.
4. Add frame-embedded usage, Decimal pricing, idempotent accumulation, API aggregates, and web
   rendering.
5. Replace CDK Harness resources and orchestration references with Runtime resources and IAM.
6. Add budget-stop orchestration and its API/UI behavior.
7. Update ADRs/docs, delete Harness-only code after parity is proven, and run a deployed smoke
   game only with explicit approval.

## Acceptance criteria

- Every Runtime model call produces exact usage and latency telemetry, including re-asks,
  confirmation calls, retries, and calls that end in degradation.
- One logical turn produces one embedded aggregate usage record and one idempotent spend update.
- `Games.totalSpendUsd`, API totals, power totals, and phase totals reconcile to the invocation
  breakdown without estimates or duplicate charges.
- Replaying the same turn-accounting operation does not increase spend a second time.
- A reached budget writes `BUDGET_STOPPED`, prevents later model stages, and preserves all spend
  already incurred by the completed stage.
- Seven power Runtimes and one narrator Runtime use one image but remain isolated by role,
  configuration, and IAM permissions.
- A Runtime restart retains conversation continuity through AgentCore Memory, while authoritative
  game continuity remains reconstructable from game state and Frames.
- Existing pydip legality, forced-tool-use, retries, salvage, and reason-coded degradation tests
  continue to pass.
- Python lint/type/tests, CDK tests/synth, web checks, and an approved deployed smoke game pass.

## Risks and open questions

- The generated export does not produce executable inline functions. Tool capture behavior and
  forced-tool guarantees therefore require explicit implementation and adversarial tests.
- Model-specific Strands/Bedrock adapters may expose usage differently. The instrumentation layer
  needs contract tests for every supported API format before those models are enabled in a
  Runtime.
- Usage must be anchored on a single existing frame. Negotiation turns with multiple messages
  attach usage only to the final emitted outcome frame to avoid double-counting.
- Per-game model overrides currently rely on Harness per-call overrides. Runtime deployment makes
  model configuration resource-scoped; retain only configurations that match the deployed stage
  resources, or explicitly design a new deployment model before restoring dynamic overrides.
- A deployed smoke game incurs real cost and requires human approval. It is the final validation,
  not a prerequisite for local implementation.