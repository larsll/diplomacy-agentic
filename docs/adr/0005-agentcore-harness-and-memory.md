# 5. AgentCore Harness + private Memory is the MVP agent execution layer

**Status:** Accepted (supersedes an earlier direct `bedrock-runtime` adapter as the execution path)

## Context

The MVP's stated evaluation goal includes AgentCore Harness and private AgentCore Memory
specifically, not just "some way to call Bedrock models." An earlier direct
`bedrock-runtime`/Converse adapter (`agents/adapter_bedrock_runtime.py`/`_converse.py`/
`handler.py`) was built first and works, but does not exercise Harness or Memory.

## Decision

AgentCore Harness is the managed agent loop for all seven national agents plus the Narrator.
Harness owns the agent loop, tool execution protocol, and session context; Step Functions owns
game-phase sequencing and all business decisions (message routing, order validation,
adjudication). One AgentCore Memory store with strict per-power namespaces
(`actorId = GAME#<gameId>#POWER#<power>`, `sessionId = GAME#<gameId>`) provides private memory —
a power's Harness never receives another power's private press, transcript, or strategy memory.
The direct `bedrock-runtime` adapter is kept only as reference/test code; no further Step
Functions wiring is added to it.

## Consequences

- CDK provisions exactly seven per-power Harnesses plus one Narrator Harness, all with static
  model/system-prompt configuration — changed only via deployment configuration and redeploy, not
  per-game.
- `pydip`, Step Functions state, and replay `Frames` remain the authoritative game record; AgentCore
  Memory is explicitly not authoritative (it records managed invocation context, which can contain
  duplicates or omissions under retry — see
  [../architecture/agents-and-prompts.md](../architecture/agents-and-prompts.md)).
- See [0006](0006-no-allowed-tools-restriction.md) and [0007](0007-distinct-tool-names-per-phase.md)
  for downstream decisions about how Harness tool configuration works in practice.
