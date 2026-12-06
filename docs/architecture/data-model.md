# Data Model

## `GameConfig` (partial overrides merged onto defaults)

```json
{
  "map": "standard",
  "powers": {
    "ENGLAND": { "provider": "bedrock-runtime", "modelId": "eu.anthropic.claude-sonnet-5", "additionalInstructions": null, "memoryWindowYears": 5 },
    "FRANCE":  { "provider": "bedrock-mantle", "modelId": "google.gemma-4-31b" },
    "GERMANY": { "provider": "bedrock-runtime", "modelId": "global.openai.gpt-5.6-terra" },
    "ITALY":   { "provider": "bedrock-runtime", "modelId": "global.xai.grok-4.7" },
    "AUSTRIA": { "provider": "bedrock-runtime", "modelId": "eu.anthropic.claude-sonnet-5" },
    "RUSSIA":  { "provider": "bedrock-mantle", "modelId": "qwen.qwen3-32b" },
    "TURKEY":  { "provider": "bedrock-mantle", "modelId": "openai.gpt-oss-120b" }
  },
  "timing": {
    "maxNegotiationRounds": 4,
    "maxMessagesPerAgentPerRound": 8,
    "orderRetryLimit": 2,
    "modelCallTimeoutSeconds": 90,
    "maxGameTurns": 6,
    "maxImmobilizedSeasons": 1
  },
  "budget": {
    "maxSpendUsd": 5.00
  },
  "promptVersion": "v2"
}
```

Validation rules (JSON Schema, `lib/config/game-config.schema.json`):
- `powers` must cover exactly the 7 standard powers. Each `(provider, modelId)` must match an
  entry in `lib/config/model-catalog.json` (`provider` is `bedrock-runtime`, `bedrock-mantle`,
  `ollama-cloud`, or `huggingface`; the last two must also be enabled for the deployment).
  Per-game overrides may select any non-deprecated catalog model; the stage default configuration only supplies
  the defaults.
- `maxNegotiationRounds` ∈ [1, 10], `maxMessagesPerAgentPerRound` ∈ [1, 10], `orderRetryLimit` ∈
  [0, 5], `modelCallTimeoutSeconds` ∈ [1, 900], `maxGameTurns` ∈ [1, 60], `maxImmobilizedSeasons` ∈
  [0, 10] (`0` disables the immobilized-power abort; optional so games stored before it was added
  stay valid — see [ADR 0012](../adr/0012-abort-game-on-immobilized-power.md)).
- `maxSpendUsd` ∈ (0, 100000]; `memoryWindowYears` ∈ [1, 100]. Integer settings given as whole
  floats (`2.0`) are stored as ints; NaN, Infinity, and non-object bodies are rejected.
- `additionalInstructions` (per power, at most 5000 characters, `null` by default) is appended to
  that power's neutral system prompt. `promptVersion` is stamped from the stage default
  configuration and logged with the game; a request that supplies it is rejected.
- `reasoningLevel` is optional per power and must name a preset for the selected model. The API
  fills the catalog default and stores the full effective request parameters in `reasoningParams`;
  clients cannot supply that internal snapshot. Neither field is present on older games or models
  without presets.

## DynamoDB tables

**`Games`**:

| PK | SK | attributes |
|---|---|---|
| `GAME#<gameId>` | `META` | resolvedConfig (full, post-merge), status (`RUNNING`\|`COMPLETED`\|`FAILED`\|`ABORTED`\|`BUDGET_STOPPED`; `HUNG` is derived on read, never stored), createdAt, createdBy (Cognito sub), totalSpendUsd (atomic counter), stats (written once by `finalize_game`, see below), immobility (`{cursor, streaks}`: the immobilized-power check's frame cursor and per-power consecutive-season counts) |

Status lifecycle: a game starts `RUNNING` and ends in one of the terminal states.
`COMPLETED`/`FAILED` are written by the API's reconciliation path
(`reconcile_game` in `lib/api/step_functions.py`) the first time a finished execution is read;
`ABORTED` (manual abort, or the immobilized-power check with `stats.endReason =
IMMOBILIZED_POWER`) and `BUDGET_STOPPED` are written by their own paths. Those paths write the
terminal frame first (`write_terminal_frame`, skipped if the latest frame already has that type)
and then `finalize_game` sets status and stats atomically, so a terminal status always has its
frame and a failed attempt can simply be retried. `finalize_game` only moves a `RUNNING` game
(or a `HUNG` record persisted by an older deployment) to a terminal status, so a read can never
overwrite `BUDGET_STOPPED` or `ABORTED`.

`HUNG` is a read-time signal only: the reconciliation path reports it when a `RUNNING` game's
execution is still in flight but has had no activity for `HUNG_AFTER_SECONDS` (default 3600; a deployment can lower it with the `hungAfterSeconds` CDK context / `make deploy hungAfterSeconds=60`, e.g. to test this path).
It is never persisted, so a hung game that later finishes reconciles to its real status, and a
hung game can still be aborted or deleted (both stop its execution). A game whose execution does
not exist (e.g. `create_game` could not start it) is reported `FAILED`, once it is older than a
short grace period. Deleting a game removes its frames, `SEQ` counter and `USAGE#*` items, with
the `META` item last so a failed delete can be retried. A Step Functions stop does not interrupt a
turn Lambda that is already running. After an abort, such a late turn can still append frames
(for example `ORDER_SUBMITTED`) behind the terminal `ABORTED` frame for a few seconds, so
`stats.frameCount` can undercount them and their spend is still recorded; after a delete it can
still write items for the deleted game. This is accepted: the status is already terminal and
correct.

`stats` (present once the game has been finalized, idempotently — the write is guarded by
`attribute_not_exists(stats)` and the status condition above): `frameCount` (replay frames), `turnCount` (distinct
negotiation phases), `endReason` (GAME_END reason such as `SOLO_VICTORY`, `LAST_POWER_STANDING`,
or the terminal status for non-victory endings), `winners` (list, absent for non-GAME_END
endings), `endedAt` (ISO timestamp of the final frame). See `lib/orchestration/game_finalizer.py`.

**`Frames`** — the replay transcript, one item per event, in play order:

| PK | SK | attributes |
|---|---|---|
| `GAME#<gameId>` | `FRAME#00001` ... `FRAME#NNNNN` | `type`, `phase` (e.g. `1901-SPRING-NEGOTIATION-R2`), `timestamp`, `payload` |

`type` ∈ `MESSAGE`, `NEGOTIATION_READY`, `NEGOTIATION_PASS`, `ORDER_SUBMITTED`, `RESOLUTION`,
`NARRATION`, `BOARD_STATE`, `DEGRADED_EVENT`, `BUDGET_STOPPED`, `ABORTED`, `GAME_ABORTED`,
`ELIMINATION`, `GAME_END`.

Example payloads:

```json
// MESSAGE
{ "from": "FRANCE", "to": "ENGLAND", "body": "..." }   // to: "PUBLIC" for press

// NEGOTIATION_READY
{ "power": "FRANCE", "via": "end_negotiation" | "submit_orders", "round": 1 }
// `round` lets a turn's MESSAGE and NEGOTIATION_READY frames, which repeat the same tokenUsage,
// be counted as one logical request; frames from before it existed omit it.

// NEGOTIATION_PASS
{ "power": "FRANCE", "round": 1, "tools": ["diary_entry"] }
// Written when a valid negotiation turn sent no message and signalled no readiness (for example
// it only called the ignored diary_entry tool). It exists so the turn's tokenUsage is not lost and
// the replay shows why the power was silent; it does not mean the power is done negotiating.
// Written by lib/orchestration/negotiation_writer.py whenever a power signals it's done
// negotiating for the round, so the Replay UI/report_game.py can show readiness explicitly
// instead of inferring it from the absence of further messages.

// DEGRADED_EVENT
{ "power": "FRANCE", "reason": "ILLEGAL_ORDER" | "MALFORMED_OUTPUT" | "TIMEOUT" | "UNEXPECTED_ERROR" | "AGENT_BUSY" | "PROVIDER_NOT_CONFIGURED" | "PROVIDER_AUTH_FAILED" | "PROVIDER_POLICY_VIOLATION", "fallback": "HOLD", "stage": "NEGOTIATION" | "ORDERS" | "NARRATION" | "DIARY" | "RETREATS" | "BUILDS", "detail": "..." }
// `UNEXPECTED_ERROR` (an uncaught harness exception) and `AGENT_BUSY` (the Runtime's Agent was
// still held by an earlier call) are infrastructure-side reasons, not model-quality ones. So are
// `PROVIDER_NOT_CONFIGURED` and `PROVIDER_AUTH_FAILED` (an external provider's secret is missing
// or unusable, or the provider rejected the key); their `detail` is fixed text with no key value.
// `PROVIDER_POLICY_VIOLATION` (OpenAI/Mantle flagged the request as violating its usage policy) is
// likewise provider-side; it keeps the stage's normal fallback and its `detail` is fixed text.
// A `TIMEOUT` written by a turn handler carries the model call limit in `detail`; one written by
// the state-machine Catch (Lambda/task timeout, crash, exhausted throttling retries) is prefixed
// with a plain-language cause followed by the raw AWS error; the frame writer keeps `TIMEOUT` only
// for a deadline or exhausted throttling and relabels any other Catch error `UNEXPECTED_ERROR`.
// The UI shows each reason code with a
// short explanation, and the Scoreboard counts all non-compliance reasons under "Other".
// `stage` identifies which state-machine phase produced the failure, so the Replay UI can route
// the event to the tab it belongs with instead of always showing it under adjudication.
// `fallback` is `HOLD` (orders), `DISBAND` (retreats/builds), or `SKIP` (negotiation/narration/
// diary) for an all-or-nothing degrade. It is `SALVAGE` (orders/retreats/builds only) when a
// rejected sheet still had a legal subset applied instead of the all-or-nothing fallback; the
// frame then also carries `orders` (the salvaged subset) and `rejected` (each dropped order with
// its reason) alongside the normal `reason`/`detail` fields. Per ADR 0009, this stays one
// reason-coded frame type rather than a separate frame, so the Replay UI and the compliance
// metric both key off the same `DEGRADED_EVENT` count.

// RESOLUTION
// payload is an array of per-order records. `source` is the order's own source: the supported
// or convoyed territory on SUPPORT / CONVOY_TRANSPORT (not an attribution). Who produced the
// record is `attributedTo` (AGENT | SYSTEM_DEFAULT), per ADR 0010. Movement records also carry
// the engine-stamped `unitType` of the ordered unit. A Winter record `{ "type": "WAIVE", "power",
// "count", "result": "blocked, no unoccupied home supply center" | "waived" }` says how many owed
// builds a polled power did not use and why; it has no `location`.
[ { "type": "SUPPORT", "location": "Marseilles", "unitType": "ARMY", "source": "Paris", "destination": "Burgundy", "power": "FRANCE", "attributedTo": "AGENT", "classification": "OFFENSIVE", "complexity": "MEDIUM", ... }, ... ]

// BOARD_STATE
{ "units": [...], "supplyCenters": {...} }

// NARRATION
// Written once per season, before negotiation, as a recap of the season that just ended
// (the phase here is the season about to begin). Spring 1901 is a short welcome note.
{ "overview": "...", "countries": [{ "power": "FRANCE", "note": "..." }], "opportunities": ["..."], "summary": "..." }

// ORDER_SUBMITTED for a builds turn where nothing legal can be built (every home supply center
// occupied) skips the model call and carries `"orders": []`, `"blockedReason":
// "NO_FREE_HOME_CENTER"` and `"requiredCount"`.

// tokenUsage — attached to every outcome frame written after a model call (ORDER_SUBMITTED,
// MESSAGE, NEGOTIATION_READY, NEGOTIATION_PASS, DIARY_ENTRY, NARRATION, DEGRADED_EVENT). One outcome frame is one
// logical agent request, and its tokenUsage aggregates every model call of that request,
// including correction re-asks. It adds no frame and no write.
{ "modelCallCount": 2, "inputTokens": 0, "outputTokens": 0, "cacheReadInputTokens": 0,
  "cacheWriteInputTokens": 0, "provider": "bedrock-runtime", "modelId": "...", "failedCallCount": 1 }
// `provider` and `modelId` together identify the model (a `modelId` can repeat across providers);
// `provider` is absent in frames written before provider identity existed.
// `modelCallCount` is completed calls (those that reported usage). `failedCallCount` is calls the
// Runtime started that never completed (timeout, throttling, provider error); it is omitted when
// unmeasured (frames from before it existed, or an older Runtime). Additional calls for a request
// = `modelCallCount + failedCallCount - 1`. Failed calls carry no tokens and never create spend
// records. See agents-and-prompts.md for what the counter does and does not observe.
// A DEGRADED_EVENT written by a Step Functions Catch (the turn Lambda failed before writing an
// outcome frame; `reason: TIMEOUT`) also carries tokenUsage with `modelCallCount: 0`. Its
// `failedCallCount` is the number of failed attempts: 1 + the 4 in-process retries after
// `BedrockThrottlingError` (retries exhausted), 1 for any other error (set by the frame writer from the Catch's
// `infraFailure` input). It is a lower bound on failed Runtime calls, and `modelId` is absent for
// the Narrator.

// ELIMINATION
// Its phase is the Winter phase whose adjustments dropped the power to zero supply centers.
{ "powers": ["GERMANY"] }   // one or more powers dropped to zero supply centers this turn

// GAME_END
{ "reason": "SOLO_VICTORY" | "LAST_POWER_STANDING" | "TURN_LIMIT", "winners": ["FRANCE"], "standings": [{ "power": "FRANCE", "supplyCenters": 18 }, ...] }
```

Frame numbering is monotonic per game (a DynamoDB atomic counter item). Replay UI queries `Frames`
by `PK=GAME#<id>` sorted by `SK`, paginated — message-by-message playback for free.

**`ModelPricing`** — a static mapping `(provider, modelId)` → `{ inputPer1k, outputPer1k }` in USD
(bundled JSON, `lib/config/model-catalog.json`), used for spend tracking. A model with no complete
price, or `billing: "subscription"`, has an unknown cost: the cost is `None` rather than zero, no
spend is recorded for it, and its usage is not limited by the game's USD budget.

**Billing mode: On-Demand for both tables** — the frame-sequence counter is a single hot item
during concurrent per-round writes (7 agents writing `MESSAGE` frames in the same round), and
On-Demand sidesteps capacity planning at this scale.

**Retention: deferred, not MVP.** No TTL is implemented — games accumulate indefinitely. See
[../deferred-work.md](../deferred-work.md).
