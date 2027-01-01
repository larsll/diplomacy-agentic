# Step Functions State Machine

**Workflow type: Standard**, not Express — chosen for visual execution history and exactly-once
semantics, which matter more here than Express's lower per-execution cost given games are
long-running (many phases, many model calls). Billing is per-state-transition.

Execution input is the fully resolved `GameConfig` (post-merge, post-validation — merging and
validation happen in the API Lambda, never mid-execution; see
[../adr/0008-config-merge-once-in-api-layer.md](../adr/0008-config-merge-once-in-api-layer.md)).

![Game loop](game-loop.png)

Generated from [diagrams/game_loop.py](diagrams/game_loop.py) (needs Pillow); regenerate it when
the season loop below changes.

High-level flow, one iteration per season/phase:

```
StartGame (init board via pydip, write initial BOARD_STATE frame)
  → Loop over phases [1901-SPRING, 1901-FALL, 1902-SPRING, ...] until game-end condition:
        → NegotiationRounds (Map state, up to $.timing.maxNegotiationRounds):
          → Round N: Map over 7 powers (concurrent) → load scoped inbox/public press →
            invoke AgentCore Harness → write MESSAGE frames and return round-local readiness
          → Choice: all powers signaled ready OR round == maxNegotiationRounds → exit loop;
            otherwise increment the round and deliver newly received messages
      → OrdersPhase: Map over 7 powers (concurrent):
          → load each power's private inbox and public press from the final negotiation round
          → invoke AgentCore Harness (submit_orders, forced tool-use)
          → Validate order against the engine
          → Choice: valid → accept | invalid → retry (up to $.timing.orderRetryLimit) →
            still invalid → DEGRADED_EVENT + fallback HOLD
          → Catch: AgentTimeoutError → DEGRADED_EVENT (reason=TIMEOUT) + fallback HOLD
      → AdjudicateOrders (pydip Lambda) → write RESOLUTION + BOARD_STATE frames
      → DiaryPhase: Map over 7 powers (concurrent) → invoke AgentCore Harness (`diary_entry`,
        best-effort) → write DIARY_ENTRY frames. Timeout/malformed → DEGRADED_EVENT, fallback SKIP
        (a missed diary entry never blocks the game).
      → CheckImmobilized (end of every Spring/Fall season; not after the Winter builds diary, whose
        frames roll into the next Spring check): an
        `ImmobilizedCheck` Lambda reads the frames written since its last run. A power with at least
        one invocation that season, all of them degraded (a salvaged order sheet or a blocked build
        is not a failure), is *immobilized*; `timing.maxImmobilizedSeasons` (default 1, `0`
        disables) consecutive immobilized seasons abort the game: status `ABORTED`, a
        `GAME_ABORTED` frame listing the failure stages and reasons, `stats.endReason =
        IMMOBILIZED_POWER`, and the execution ends (see ADR 0012).
      → NarrateResolution (see "Narrator agent" below) → write NARRATION frame
      → RetreatsPhase (if any dislodged units): single decision pass per affected power, no
        multi-round negotiation — same retry/degraded handling as OrdersPhase. `RETREAT`/`DISBAND` orders wired via
        `adjudicate_retreats`/`select_retreat_powers`/`validate_retreat_orders`.
      → BuildsPhase (Winter): same pattern. `BUILD`/`DISBAND` orders wired via
        `adjudicate_adjustments`/`select_adjustment_powers`/`validate_adjustment_orders`. Each
        power's prompt is given `availableBuildLocations` (the specific unoccupied home supply
        centers it may build at) rather than just a count. If a power has builds available but
        submits none, a one-time `ConfirmBuildForfeiture` re-ask fires before the forfeiture is
        accepted, reusing the retry-loop infrastructure via a `buildConfirmed` flag rather than
        counting against `orderRetryLimit`. A power owed builds with no unoccupied home supply
        center is not asked at all: the handler writes an `ORDER_SUBMITTED` frame with
        `blockedReason: "NO_FREE_HOME_CENTER"`, and the Winter `RESOLUTION` carries a `WAIVE`
        outcome that later prompts and the Replay UI show.
      → CheckSpend: read running totalSpendUsd from Games table → over $.budget.maxSpendUsd? →
        BUDGET_STOPPED frame + end execution
      → CheckWinCondition: a power controls 18+ of 34 supply centers (SOLO_VICTORY), OR only one
        power still holds any supply centers after eliminations (LAST_POWER_STANDING), OR the
        configurable max-turn cutoff is reached with no outright winner (TURN_LIMIT — power(s)
        tied for the most supply centers win; ties are a joint/draw result) → GAME_END frame with
        `reason`, `winners`, and the full final `standings`. After each Winter Adjustments phase
        (the only point supply-center ownership changes), `SelectActivePowers` drops any power now
        holding zero supply centers from every later phase this game and writes an ELIMINATION
        frame (labelled with that Winter phase and written before the adjustments `RESOLUTION`/
        `BOARD_STATE` frames); if that leaves exactly one power, the game ends immediately as
        `LAST_POWER_STANDING`. `ComputeStandings` ranks all seven original powers regardless of
        which condition ended the game.
```

## Recorded decision: chained per-phase executions (not yet implemented)

Live `dev` games showed X-Ray traces reaching several thousand spans per execution — unusable for
debugging a specific phase, since one Step Functions execution accumulates every state transition
across every negotiation round, every power, every phase, for the entire game.

The proposed fix is to make each **phase** of a turn its own Step Functions execution, chained via
a `states:startExecution` task at the end of one phase's execution instead of an in-execution
`.next()` transition, with `gameState`/`harnesses`/`turnState`/`narrativeSummary` read from and
written back to the `Games` table's `META` item rather than threaded through execution input.
Per-power Harnesses and AgentCore Memory/IAM scoping are unaffected either way. **This is a
recorded decision, not an implemented one** — the state machine still runs as a single execution
per game today. Revisit via the `orchestration-stack.ts` rewrite, phase-by-phase, so each cut is
independently jest/synth/smoke-tested.

## Throttling vs. degradation — two different failure classes

- **Throttling** (`ThrottlingException`/HTTP 429 from Bedrock) is infrastructure-level and
  transient — it says nothing about model quality and must never count toward the
  compliance/degradation metric. Retried inside the turn Lambda (`harness_bridge/client.py`: 4
  retries, 2 s then doubling backoff, one budget per turn), silent, no `DEGRADED_EVENT` frame.
  Each failed attempt is counted in the frame's `tokenUsage.failedCallCount`, so recovered
  throttling is visible as technical retries. The Step Functions Task states carry no
  `BedrockThrottlingError` `Retry` (a Step Functions retry cannot report its attempt count to the
  next attempt). The turn Lambdas run for up to 600 s and the Task states time out at 620 s, to
  cover five throttled calls (each up to the model-call deadline), the backoff and a final call.
- **Model-quality failures** (illegal order, malformed tool call, genuine timeout after throttling
  retries are exhausted) are the business-level `Catch` → retry-with-correction →
  `DEGRADED_EVENT` + fallback-to-hold path above. These *do* count toward the compliance metric.
- A throttling error that survives the in-process retries fails the Lambda and reaches the `Catch`
  that writes the degraded frame; the `Catch` reports the 1 + 4 failed attempts. A call the
  Runtime's deadline ended (`stopReason: "deadline_exceeded"`, `ModelDeadlineError`) is retried and
  counted the same way but is labelled as a reached call limit rather than throttling, so a
  `modelCallTimeoutSeconds` that is too short is not mistaken for a throttled model. The frame's
  detail carries the Lambda's error message only, never its stack trace. See
  [../adr/0009-degraded-and-compliance-are-one-signal.md](../adr/0009-degraded-and-compliance-are-one-signal.md).
- **Busy Runtime agent** (`ConcurrencyException`: an earlier call still holds the power's single
  Agent) is neither throttling nor a timeout. The Runtime returns `stopReason: "agent_busy"`, the
  bridge raises `AgentBusyError`, and the safety net writes a `DEGRADED_EVENT` with `reason:
  AGENT_BUSY` immediately. It is not retried by Step Functions (a retry only adds load), and like
  `UNEXPECTED_ERROR` it is infrastructure-side and not in the Scoreboard's compliance counts. The
  Runtime enforces the per-call deadline with a hard cancel, so an abandoned call releases the
  Agent shortly after the deadline even when the provider stream is silent.
- **Known limitation: infrastructure-failure label on Winter disbands.** The Step Functions
  `Catch` on the builds turn (`WriteBuildsInfraFailure`) always writes `fallback: SKIP`. The
  Lambda safety net labels the fallback `DISBAND` when disbands are owed, but the Catch is reached
  only when the Lambda itself never gets to degrade the turn (throttling retries exhausted, crash,
  out-of-memory, or the Lambda/task timeout), so a disband turn that fails this way is labelled
  `SKIP`. It is rare and cosmetic: the engine still disbands the right units through civil
  disorder and records them as `SYSTEM_DEFAULT`. Tracked in #212. Only Bedrock throttling (inside
  the turn Lambda) and CDK's default Lambda service-exception errors are retried; other failures
  go straight to the Catch.
- **External provider credential failures** (`ollama-cloud`, `huggingface`): the Runtime returns
  `stopReason: "provider_not_configured"` (secret missing, empty, malformed, or unreadable) or
  `"provider_auth_failed"` (the provider rejected the key after one refresh). The bridge raises
  `ProviderConfigurationError` / `ProviderAuthenticationError` and the safety net writes a
  `DEGRADED_EVENT` with `PROVIDER_NOT_CONFIGURED` / `PROVIDER_AUTH_FAILED`. Neither is retried and
  neither falls back to another model or provider. Provider 429, 5xx, and dropped streams are
  `model_unavailable` and follow the throttling retry.
- **Provider policy rejections** (OpenAI/Mantle "flagged as potentially violating our usage
  policy", surfaced as an `openai.APIError`): the Runtime returns `stopReason:
  "provider_policy_violation"`, the bridge raises `ProviderPolicyViolationError`, and the safety
  net writes a `DEGRADED_EVENT` with `PROVIDER_POLICY_VIOLATION` and the stage's normal fallback.
  It is not retried (the same prompt is rejected again) and, being provider-side, is not in the
  Scoreboard's compliance counts. The Runtime logs the sanitized, truncated provider message.

## Narrator agent

A single, dedicated `NARRATOR` AgentCore Harness (not per-power, always a fixed cheap model — not
part of the per-game model comparison) is invoked once per season, at the start of the turn and
before negotiation, to recap the season that just ended. It reads the authoritative
`$.gameState` and a running `$.narrativeSummary` string threaded through Step Functions state
(seeded empty at game start; the empty value is what triggers the short Spring 1901 welcome note).
Its forced `narrate` tool returns `{overview, countries, opportunities, summary}`: the
structured recap is rendered into the `NARRATION` frame payload and also threaded forward as
`$.narration` so the first negotiation round of the season can reference it, while `summary`
replaces `$.narrativeSummary` for the next call — a rolling recap without relying on AgentCore
Memory for continuity. Timeout/malformed call → `DEGRADED_EVENT` (fallback SKIP) and both
`$.narrativeSummary` and `$.narration` are left unchanged/blank. The three season boundaries that
fire it are: Spring 1901 (welcome, no prior season), every Fall (after the previous Fall
diary/retreat/build block), and every year-end (after `IncrementTurn`), all of which funnel into
`InitializeNegotiationRound` before `NegotiationTurns`.

## Implementation notes

- **JSONata** expressions against `$states.input`/`$states.result` for all Choice/Map conditions —
  keeps timing config genuinely data-driven instead of hardcoded into the ASL.
- Every model-invoking Task state gets a `Catch` for
  `AgentTimeoutError`/`AgentMalformedOutputError` routing to the degraded-event + hold path, plus a
  `TimeoutSeconds` from `$.timing.modelCallTimeoutSeconds`. Throttling is retried inside the turn
  Lambda, not by a `Retry` block.
- Spend tracking: the Harness-invocation accounting handler writes token usage back to
  `Games.totalSpendUsd` via atomic `UpdateItem` (`ADD totalSpendUsd :cost`) immediately after each
  agent turn, using the static pricing table.
- Frame sequence numbers: an atomic counter item (`GAME#<id>` / `SEQ`) in the `Games` table.
  Single-frame writes increment by one; multi-message turns reserve a contiguous range with one
  atomic `UpdateItem ADD` and use `BatchWriteItem` for the frames.
- **Abort control:** `POST /games/{gameId}/abort` calls `StopExecution`, with a corresponding
  button in the Cloudscape Replay view, so a misbehaving or runaway game can be killed manually. On
  abort, a final `ABORTED` frame reflects it was a manual stop, not a natural game end.
