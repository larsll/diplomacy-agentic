# Data Model

## `GameConfig` (partial overrides merged onto defaults)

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

Validation rules (JSON Schema, `lib/config/game-config.schema.json`):
- `powers` must cover exactly the 7 standard powers. Provider/model assignments are deployment
  configuration and must match the stage's default configuration; per-game overrides may set only
  `promptOverride`.
- `maxNegotiationRounds` ∈ [1, 10], `maxMessagesPerAgentPerRound` ∈ [1, 10], `orderRetryLimit` ∈
  [0, 5].
- `maxSpendUsd` > 0.

## DynamoDB tables

**`Games`**:

| PK | SK | attributes |
|---|---|---|
| `GAME#<gameId>` | `META` | resolvedConfig (full, post-merge), status (`RUNNING`\|`COMPLETE`\|`BUDGET_STOPPED`), createdAt, createdBy (Cognito sub), totalSpendUsd (atomic counter) |

**`Frames`** — the replay transcript, one item per event, in play order:

| PK | SK | attributes |
|---|---|---|
| `GAME#<gameId>` | `FRAME#00001` ... `FRAME#NNNNN` | `type`, `phase` (e.g. `1901-SPRING-NEGOTIATION-R2`), `timestamp`, `payload` |

`type` ∈ `MESSAGE`, `NEGOTIATION_READY`, `ORDER_SUBMITTED`, `RESOLUTION`, `NARRATION`,
`BOARD_STATE`, `DEGRADED_EVENT`, `GUARDRAIL_INTERVENTION`, `BUDGET_STOPPED`, `ABORTED`,
`ELIMINATION`, `GAME_END`, `USAGE_REPORTED`.

Example payloads:

```json
// MESSAGE
{ "from": "FRANCE", "to": "ENGLAND", "body": "..." }   // to: "PUBLIC" for press

// NEGOTIATION_READY
{ "power": "FRANCE", "via": "end_negotiation" | "submit_orders" }
// Written by lib/orchestration/negotiation_writer.py whenever a power signals it's done
// negotiating for the round, so the Replay UI/report_game.py can show readiness explicitly
// instead of inferring it from the absence of further messages.

// DEGRADED_EVENT
{ "power": "FRANCE", "reason": "ILLEGAL_ORDER" | "MALFORMED_OUTPUT" | "TIMEOUT", "fallback": "HOLD", "stage": "NEGOTIATION" | "ORDERS" | "NARRATION" | "DIARY" | "RETREATS" | "BUILDS", "detail": "..." }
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
{ "phase": "1901-SPRING", "unitResults": [...], "dislodged": [...] }

// BOARD_STATE
{ "units": [...], "supplyCenters": {...} }

// NARRATION
// Written once per season, before negotiation, as a recap of the season that just ended
// (the phase here is the season about to begin). Spring 1901 is a short welcome note.
{ "overview": "...", "countries": [{ "power": "FRANCE", "note": "..." }], "opportunities": ["..."], "summary": "..." }

// GUARDRAIL_INTERVENTION
{ "power": "TURKEY", "reason": "INSULTS" | "VIOLENCE" | "SEXUAL" | "HATE" | "CUSTOM_WORD_FILTER", "action": "BLOCKED" | "MASKED" }

// ELIMINATION
{ "powers": ["GERMANY"] }   // one or more powers dropped to zero supply centers this turn

// GAME_END
{ "reason": "SOLO_VICTORY" | "LAST_POWER_STANDING" | "TURN_LIMIT", "winners": ["FRANCE"], "standings": [{ "power": "FRANCE", "supplyCenters": 18 }, ...] }

// USAGE_REPORTED
{ "power": "FRANCE", "modelId": "global.anthropic.claude-sonnet-5", "costUsd": 0.007145, "costComputed": true, "inputTokens": 2500, "outputTokens": 300, "cacheReadInputTokens": 200, "cacheWriteInputTokens": 100, "latencyMs": 4200, "phase": "negotiate" }
// One per Harness invocation (so retry/confirmation/salvage calls each get their own record).
// `costUsd` is computed from lib/config/model-catalog.json; when it could not be priced
// (unknown model, or no pricing entry) `costComputed` is false and `assumptions` explains the
// fallback (e.g. cache tokens billed at the input price for a model without cache prices).
// The frame's top-level `phase` carries the same label as `payload.phase`.
```

Frame numbering is monotonic per game (a DynamoDB atomic counter item). Replay UI queries `Frames`
by `PK=GAME#<id>` sorted by `SK`, paginated — message-by-message playback for free.

**`ModelPricing`** — a static mapping `modelId` → pricing in USD per 1k tokens (bundled JSON,
`lib/config/model-catalog.json`), used for spend tracking. Each entry carries
`inputPricePer1k` and `outputPricePer1k`, plus — where the model supports prompt caching (the
Anthropic Claude models) — `cacheReadPricePer1k` and `cacheWritePricePer1k`. Models without the
cache fields are billed for cache tokens at the input price, and that assumption is recorded on
the usage frame (see `USAGE_REPORTED` below).

**`totalSpendUsd` accounting** — every AgentCore Harness invocation records a `USAGE_REPORTED`
frame. When the invocation's usage could be priced (a known model with prices),
`_record_invocation_usage` also issues a single atomic DynamoDB `ADD totalSpendUsd <costUsd>` on
the game's `META` item, so concurrent per-power writes accumulate without lost updates.
`totalSpendUsd` is therefore the sum of all *computable* costs for the game; invocations whose
usage could not be priced still write a `USAGE_REPORTED` frame (with `costComputed: false`) so the
spend stays visible and attributable even though it is not added to the total.

**Billing mode: On-Demand for both tables** — the frame-sequence counter is a single hot item
during concurrent per-round writes (7 agents writing `MESSAGE` frames in the same round), and
On-Demand sidesteps capacity planning at this scale.

**Retention: deferred, not MVP.** No TTL is implemented — games accumulate indefinitely. See
[../deferred-work.md](../deferred-work.md).
