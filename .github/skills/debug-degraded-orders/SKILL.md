---
name: debug-degraded-orders
description: 'Root-cause a degraded turn (DEGRADED_EVENT frame, "X degraded (ILLEGAL_ORDER/MALFORMED_OUTPUT/TIMEOUT) — fallback: HOLD/DISBAND") or any other harness/model tool-call bug in this repo. Use when a user reports a degraded power, an illegal order, a stuck/timed-out turn, or a specific game/execution ID and wants to know why an agent produced bad orders. Covers finding the right CloudWatch log group per turn type, filtering for the raw model tool-call JSON, and the "generic sibling-key scan" recovery pattern used for model key-corruption bugs.'
---

# Debug Degraded Orders / Harness Bugs

## When to Use
- User reports a `DEGRADED_EVENT` (`reason`: `ILLEGAL_ORDER` / `MALFORMED_OUTPUT` / `TIMEOUT`,
  `fallback`: `HOLD` / `DISBAND`) for a specific game ID, power, and phase.
- User pastes an `IllegalOrderError` detail message and wants root cause.
- A power's orders look wrong, empty, or a turn appears stuck/timed out.

## Key Facts

- **`pydip` (`engine/adjudicator.py`) is the sole source of order-legality errors.** The literal
  `detail` text quoted in a `DEGRADED_EVENT` (e.g. `"Your MOVE order for the unit at 'X' ...
  is illegal"`) comes from there, not the LLM or `harness_bridge.py`.
- **`DEGRADED_EVENT` frame payloads are NOT visible in Step Functions execution history/output.**
  Handlers return only `{"power": ..., "orders": []}` on degrade. You must go to CloudWatch Logs
  (or the Frames DynamoDB table directly) to see the real `detail` text and, more importantly, the
  raw model tool-call JSON that caused it.
- **Each turn type has its own CloudWatch log group**, even though they all run the same
  `agents/harness_bridge.py` handler code. Do not assume one group covers all turn types —
  check the specific Lambda's `LoggingConfig.LogGroup` (see Procedure step 2). Groups follow the
  pattern `AiDiplomacy-Agent-dev-HarnessBridgeLogs...` (negotiation/diary/retreats/builds/narrator
  in some deployments) or `AiDiplomacy-Orchestration-dev-<TurnType>Logs...` (e.g. `OrdersTurnLogs`)
  — these are custom, NOT the default `/aws/lambda/<function-name>` group.
- **`orderRetryLimit` (default 2 → 3 total attempts)** in `timing` config: after that many failed
  `_validate_orders` calls for a turn, the handler gives up and degrades. Each attempt gets its own
  `Invoking harness` / `Harness returned tool calls` log pair.
- **Known model-specific key-corruption bugs** (grammar-constrained-decoding artifacts, not
  one fixed typo — the same model garbles different field names in different ways):
  - `google.gemma-4-31b`: BUILD orders' `unitType` → e.g. `"unitType softmax"`; MOVE orders'
    `destination` → e.g. `"destination-province"` or `"to"`/`"target"`.
  - Fix pattern used both times: a `_recover_*` helper in `agents/harness_bridge.py` that scans
    the order dict's *other* keys for one that looks right (a value in `("ARMY","FLEET")` for
    builds; a key name containing `"destination"` for moves) rather than hardcoding the exact
    garbled key text, since it varies. See `_recover_build_unit_type()` and
    `_recover_move_destination()`.
  - `zai.glm-4.7-flash`: can fail to converge across retries on genuinely bad reasoning (e.g.
    submitting non-adjacent multi-hop moves as single-turn MOVEs) even with correct
    `IllegalOrderError` feedback — this is a model-quality issue, not a code bug; don't add a
    recovery heuristic for it.
  - `kimi-k2.6` (ollama-cloud): sees flat/top-level schemas but not nested array-item fields,
    so it guesses order/message keys (`order`, `unit`, `from`, `to`; `content`, `recipient`)
    and keeps guessing differently each retry. Degrades look like `no unit at 'None'` or
    `messages[0] must have a non-empty 'body'`. Fix (game `f40003d1`): rejection feedback now
    appends the full expected field list (`harness_bridge/order_shape.py`,
    `negotiation_writer._message_shape_hint`) rather than adding per-alias recovery.
- **`reason: UNEXPECTED_ERROR` with VALID orders already accepted = post-acceptance harness
  error, NOT a bad model output.** Signature: `Orders accepted` / `Build orders accepted`
  (or a valid `ORDER_SUBMITTED` frame) appears, then a *second* `Invoking harness`, then
  `Unexpected error degrading turn to fallback` → HOLD/DISBAND. That second invoke is the
  fire-and-forget `_send_confirmation()` call, not a genuine model retry — the real work was
  already validated and persisted before the failure. Root cause class: the confirmation call
  raised a streaming `ClientError`/`EventStreamError` (e.g. `runtimeClientError … maximum
  token limit`) that escaped `_send_confirmation`'s `contextlib.suppress(...)`, propagated
  into `_safety_net`, and clobbered valid orders with a fallback. A degraded event this shape is
  a control-flow/exception bug (the turn was fine), distinct from the key-corruption and
  model-quality cases above — don't misdiagnose it as a model problem. Seen on
  `eu.amazon.nova-pro-v1:0`, game `0a477edd` (#46; fix #47).

## Procedure

1. **Find the state-machine ARN and execution's start time.** Do not use
  `aws stepfunctions list-state-machines`: diagnostic roles commonly lack that broad
  permission. Obtain the ARN from the synthesized deployment artifact (for example,
  `cdk/cdk.out/AiDiplomacy-Orchestration-dev.template.json`), from the stack's
  CloudFormation outputs/resources, or from a previously recorded execution ARN. Then:
   ```bash
   aws stepfunctions list-executions \
     --state-machine-arn arn:aws:states:eu-central-1:180406016328:stateMachine:AiDiplomacy-Orchestration-dev-Game \
     --no-cli-pager --output table \
     --query "executions[?contains(name,'<gameId>')].{name:name,start:startDate,status:status}"
   ```

2. **Find the right log group for the failing turn type.** Don't guess — resolve it from the
   actual Lambda physical name (via CloudFormation `list-stack-resources` if you don't already
   know it, then):
   ```bash
   aws lambda get-function --function-name <physical-name> \
     --query "Configuration.LoggingConfig.LogGroup" --no-cli-pager
   ```
   If a search in one group comes back empty/near-empty, don't assume the event didn't happen —
   check whether that turn type actually logs to a *different* group.

3. **Search for the degrade first** to get the exact phase/timestamp and `detail` text:
   ```bash
   LG="<log-group>"
   START=$(date -d "<execution-start>" +%s000)
   END=$(date -u +%s000)   # or an end time shortly after, for finished games
   aws logs filter-log-events --log-group-name "$LG" \
     --start-time $START --end-time $END \
     --filter-pattern "Degrading" --no-cli-pager --output json
   ```
   (Bare-word filter patterns work as substring/token matches; avoid filter patterns with raw
   colons or complex quoting — they can raise `InvalidParameterException`. Prefer a single
   distinctive word from the message, e.g. a territory name or `"Degrading"`.)

4. **Pull the raw `Harness returned tool calls` events for that power**, narrowed to a tight
   window right before the degrade timestamp (each retry attempt is a separate
   `Invoking harness` / `Harness returned tool calls` pair, typically seconds apart):
   ```bash
   aws logs filter-log-events --log-group-name "$LG" \
     --start-time <ms-before-degrade> --end-time <ms-of-degrade> \
     --filter-pattern "FRANCE" --no-cli-pager --output json > /tmp/events.json
   python -c "
   import json
   d = json.load(open('/tmp/events.json'))
   for e in d['events']:
       print(e['timestamp'], e['message'][:200])
   "
   ```
   Then print the full `message` for the `"name": "submit_orders"` (or relevant tool) events to
   see the exact `input` JSON the model produced across all retry attempts — this is where
   key-corruption bugs are visible directly (compare the `input.orders` shape across attempts).

   If the turn Lambda logs at WARNING (only the `Degrading …` line appears), get the raw calls
   elsewhere: `PYTHONPATH=lib python -m scripts.report_game --stage dev --game-id <id>` for the
   degrade details, `PYTHONPATH=lib python -m scripts.inspect_agentcore_memory <id>` for every
   `toolUse` input and `toolResult` feedback per power (JSON under `powers.<POWER>.events`), and
   the Runtime log group `/aws/bedrock-agentcore/runtimes/Diplomacy<Stage><POWER>-*-DEFAULT`
   for the model's own text between attempts.

5. **Decide if it's a code bug or a model-quality issue.**
   - Corrupted/garbled key name holding an otherwise-valid value → code bug, add a generic
     sibling-key-scan recovery helper (see Key Facts) plus a regression test in
     `agents/tests/test_adapters.py` reproducing the exact observed payload.
   - Genuinely wrong/missing values (bad reasoning, hallucinated adjacency, no destination
     anywhere) even after specific `IllegalOrderError` feedback → model-quality issue, not a bug;
     report as such rather than adding a heuristic.

6. **After any fix**: run `pytest agents/tests/test_adapters.py -q`, and append the finding to
   `/memories/repo/degraded-orders-bugs.md` (model name, game ID, symptom/root-cause, fix summary)
   so future investigations don't repeat the log-group-discovery step.
