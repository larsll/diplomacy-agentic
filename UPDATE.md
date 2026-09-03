# Diplomacy AI Demo — Refactor Instructions

## Context

This is an AWS Bedrock AgentCore Harness-based Diplomacy board game demo with seven LLM-powered Great Power agents orchestrated via AWS Step Functions. The current implementation has several structural issues that need to be addressed before the demo. Below are the required changes in priority order.

---

## 1. Step Functions — Replace Single Execution with Per-Phase Chained Executions

**Problem:** One long-running Step Functions execution with a Map loop over phases produces a single X-Ray trace for the entire game. Current trace size is already 4.2MB for a short game, well past the 500KB X-Ray limit, causing silent span truncation in CloudWatch.

**Fix:** Replace the phase loop with chained executions — each phase is its own Step Functions execution.

- Each execution handles exactly one phase
- The final state of each execution is a `StartExecution` task that launches the next phase
- Pass only `gameId`, `phase`, `year`, `season` between executions
- All game state read from and written to DynamoDB, not carried in execution input
- Game over condition: terminal state does not fire `StartExecution`

```json
{
  "Type": "Task",
  "Resource": "arn:aws:states:::states:startExecution",
  "Parameters": {
    "StateMachineArn": "${StateMachineArn}",
    "Input": {
      "gameId.$": "$.gameId",
      "phase.$": "$.nextPhase",
      "year.$": "$.nextYear",
      "season.$": "$.nextSeason"
    }
  },
  "End": true
}
```

**Result:** One X-Ray trace per phase (~20-30 spans), navigable in CloudWatch by phase name.

---

## 2. Session Boundary — One Session Per Power Per Year

**Problem:** Current session spans the entire game, causing unbounded token accumulation across all phases.

**Fix:** Reset session annually per power.

- `runtimeSessionId`: `GAME-{gameId}-POWER-{power}-YEAR-{year}`
- `actorId`: `GAME-{gameId}-POWER-{power}` — unchanged, this is the persistent memory identity
- First user message of each year session:
  1. Diary summary from prior year (read from DynamoDB)
  2. Current board state

Board state is injected at two points per year:
- Session start (beginning of Spring)
- After each adjudication (Spring and Winter)

---

## 3. Harness — Collapse Seven to One

**Problem:** Seven identical Harnesses, one per power, doing the same job.

**Fix:** Deploy one shared Harness for all seven powers.

- `actorId` handles all memory isolation between powers — the Harness definition is power-agnostic
- Model override at invocation time via `model.bedrockModelConfig.modelId` handles per-power model variation if needed
- Remove `shell` and `file_operations` from tool definitions — these are leaking in as Strands defaults and must be explicitly excluded
- Tools to expose: `send_message`, `end_negotiation`, `submit_orders`, `diary_entry`, `narrate`

---

## 4. Tool-Driven Conversation Loop

**Problem:** Current implementation uses fresh `invoke_harness` calls for retries, making each retry stateless. Tool results are not fed back to the Harness, breaking the Bedrock Converse message structure (every `toolUse` must have a corresponding `toolResult`).

**Fix:** Implement a proper tool result loop. The orchestrator executes each tool call and feeds the result back as the next user message, staying within the same session.

### Tool Result Definitions

**`send_message`**
```
tool_result: "Message delivered"
+ current inbox (messages received since last delivery)
```
Agent may then send more messages or call `end_negotiation`.

**`end_negotiation`**
```
tool_result: "Readiness noted, {n}/7 powers ready"
+ inbox: any messages received after you signalled ready
```
Agent may respond by sending more messages (re-entering negotiation) or calling `end_negotiation` again.

**`submit_orders`**

On success:
```
tool_result: "Orders accepted"
```
On failure:
```
tool_result: "Invalid orders: {specific reason}. Resubmit all orders for every unit you control."
```
Retry stays within the same session — the agent sees its own failed attempt and the rejection in one coherent context. No fresh invocations needed.

**`diary_entry`**
```
tool_result: "Recorded"
```
Write diary content to DynamoDB. Session ends — no further turns.

**`narrate`**
```
tool_result: "Published"
```
Write narration to DynamoDB/transcript store. Session ends.

---

## 5. Negotiation Loop Logic

### Exit Conditions (either fires first)
1. **Simultaneous ready:** All seven powers have called `end_negotiation` and no new `send_message` has been sent since the last power signalled ready
2. **Round limit:** Configurable maximum negotiation rounds reached (already implemented)

### Reset Condition
A `send_message` from any power resets the simultaneous ready condition. Powers who already called `end_negotiation` receive one more inbox delivery via tool result and may re-engage or call `end_negotiation` again.

### Step Functions Logic
```
After each negotiation round:
  Choice state:
    - all_ready AND no new messages this round → transition to orders phase
    - round_limit_reached → transition to orders phase  
    - otherwise → next negotiation round
```

`all_ready` flag and per-power ready status stored in DynamoDB, reset whenever any power sends a message.

---

## 6. Diary Entry — Cross-Session Memory Bridge

The diary entry is the only information that crosses year boundaries. The diary prompt must instruct the agent to explicitly record:

- Own supply centre count and locations
- Key rival supply centre counts
- Current unit positions
- Active alliances and their reliability
- Suspected betrayals or threats
- Strategic intent for the coming year

This is injected as the first user message of the next year's session. It is the agent's only memory of prior years — make it complete enough to reason from.

---

## 7. Observability — Power Identity in Logs

**Problem:** `actorId` is not surfaced in AgentCore trace span attributes. All seven power spans look identical in CloudWatch except for user message content.

**Fix:** Add a structured log line in the Lambda immediately before `invoke_harness`:

```python
logger.info(
    "Invoking harness",
    extra={
        "gameId": event["gameId"],
        "power": event["power"],
        "phase": event["phase"],
        "year": event.get("year"),
        "actorId": actor_id,
        "runtimeSessionId": session_id,
    }
)
```

Correlate logs to traces via `traceId` from the X-Ray context. This gives power-level filterability in CloudWatch Logs Insights without waiting for AWS to surface `actorId` natively in spans.

---

## 8. What Is Not Needed for the Demo

- **AgentCore Memory resource** — DynamoDB + diary entries is sufficient for cross-session persistence
- **Per-power Harnesses** — `actorId` does all identity work, one Harness is enough
- **Historical board state retrieval tool** — diary entry captures strategic history adequately
- **Board state in Memory** — inject it directly into the user message at session start and post-adjudication

---

## Open Question to Verify

After per-phase chained executions are implemented, check whether `runtimeSessionId` is honoured verbatim in span attributes or replaced with an internal UUID. Inspect `session.id` in CloudWatch spans from a Lambda invocation and compare to the structured string passed in the event. This determines whether session IDs are human-readable in traces or require log correlation to decode.
