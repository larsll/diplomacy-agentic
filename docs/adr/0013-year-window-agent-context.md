# 13. Agent context is a window of the current game year, the last five complete years, and the power's diary

**Status:** Accepted (2026-10-29).

## Context

Each power's Strands session keeps the whole game transcript, including a full game-state JSON in
most turn prompts. A 200k-context model (Haiku 4.5) overflowed after about eight years. The
Strands `SummarizingConversationManager` then asked the model to summarize a history full of tool
calls; the reply could contain a `toolUse` block, Strands stored it as a user message, Bedrock
rejected every later call with `User messages cannot contain tool uses`, and the poisoned summary
was persisted in the AgentCore session (#138).

## Decision

- Replace summarization with `YearWindowConversationManager`
  (`runtime/diplomacy_turn_agent/year_window.py`). It makes no model call.
- Keep the last `memoryWindowYears` complete game years plus the current, unfinished one,
  configured per power under `powers.<POWER>` in the game config (integer >= 1, default 5). With
  a window of 1, 1901 is still in context during 1902 and is compressed at 1903's first prompt.
  The year of a message comes from the phase in its turn prompt
  (`1905-FALL-MOVEMENT`); messages without one belong to the preceding prompt's year. History is
  cut only at a year's first prompt, so tool calls and results stay paired.
- When years are dropped, the power's own `diary_entry` summaries and plans from them are kept in
  a short digest at the head of the history. Nothing else from dropped years is kept.
- A context overflow always drops at least the oldest year, even inside the window, and raises
  only when the history spans a single year.
- The window stays measured in whole game years, not turns, to keep the pairing guarantee above.
  The API layer merges and validates `memoryWindowYears` once (ADR 0008); the harness bridge reads
  it from the power's resolved config and sends it to the Runtime on every invocation, which
  applies it as the manager's `keep_years` for that power. Powers in one game may differ.
- The value is not stored in the session. A `BeforeInvocationEvent` hook applies it once the
  agent's busy guard is held, so an `agent_busy` rejection cannot change the active turn's
  retention. A request that omits it restores the default of 5. If it changes for a running
  session, a smaller window trims at the next turn; a larger one only keeps what has not yet been
  trimmed (earlier years remain only as diary digest).
- The manager state (trim offset and diary entries) is stored in the AgentCore session. Sessions
  written by the former summarizing manager restore with their trim offset only.
- The Narrator is outside the window: it has no persisted session. Each narration starts from an
  empty history and carries its continuity in `previousSummary`, so a failed or oversized turn
  cannot poison later seasons and its history never grows. Its retries replay the full context.

## Consequences

- The overflow failure and its poisoned-session loop cannot recur, and no model call is spent on
  compaction.
- The history changes once a year, when the oldest year leaves the window. That rewrites the
  provider's prompt cache for the power once a year, instead of on every turn.
- A power forgets older press, orders and board states. It keeps its own diary and gets the
  current board state in each phase.
- Six years (five complete plus the current one) must fit the smallest model context. At about
  25k tokens per year, Haiku 4.5 uses roughly 75% of its window; a game with more negotiation
  rounds or a smaller-context model may still overflow, which the overflow path then handles one
  year at a time.
- The digest grows by one entry per diary turn and is never pruned.
