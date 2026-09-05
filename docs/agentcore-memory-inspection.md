# AgentCore Memory Inspection

AgentCore Memory is diagnostic agent context, not the authoritative game transcript. Replay frames in DynamoDB remain the source of truth for messages, accepted orders, adjudication, and board state.

## Inspect a game

Activate `.venv` once in the persistent terminal, then run:

```bash
python scripts/inspect_agentcore_memory.py <game-id> > /tmp/agentcore-memory.json
```

The script resolves the shared Memory physical ID from the `AiDiplomacy-Agent-dev` CloudFormation stack and reads all seven per-power actor namespaces with `ListEvents` and `GetEvent`. It is read-only and uses the same actor/session ID normalization as the Harness bridge (`GAME-{gameId}-{POWER}` per-power session, `GAME-{gameId}-POWER-{POWER}` actor).

Reasoning records are included as `assistantReasoning` entries with event IDs, timestamps, block counts, text lengths, and opaque-signature lengths and SHA-256 digests. The inspector does not print private reasoning text or the replay-only signature itself. `textOmitted` distinguishes redaction from absence: `false` with `textCharacterCount: 0` means AgentCore stored no readable reasoning text. Explicit tool-use and tool-result blocks are retained when present.

## Verified behavior

The two-round game `smoke-readiness-batch-20260827T081755Z` established the following:

- Every power had an isolated actor namespace under the shared game session.
- Round-one memory contained the initial board and no received messages.
- Round-two memory contained only that power's private inbox plus public press. The authoritative board remained unchanged because negotiation-time `submit_orders` calls are readiness signals only.
- Most namespaces stored user context and empty managed agent-state snapshots, but no outgoing tool-call transcript or explicit assistant response.
- Russia contained two signed assistant reasoning records. Both are visible in the inspection output, but AgentCore stored an empty text field in each; only opaque signatures of 14,000 and 13,436 characters were present.
- Managed retries can duplicate input events: Italy stored the same round-two user event twice and Russia stored it three times. Consumers must treat Memory events as an invocation history, not an exactly-once business-event stream.

Use DynamoDB replay frames when checking what was actually sent or executed. Use AgentCore Memory to diagnose what context a power received and how managed invocations/retries were recorded.