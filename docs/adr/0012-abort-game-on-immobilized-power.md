# 12. A game aborts when a power is immobilized for a season

**Status:** Accepted (2026-10-25).

## Context

Every failed agent invocation degrades to a fallback (`HOLD`, `DISBAND`, `SKIP`) and the game plays
on ([ADR 0009](0009-degraded-and-compliance-are-one-signal.md)). That is right for a single flaky
call, but when a power's model or runtime is broken for good, the rest of the game is played
against a power that does nothing, and the budget is spent on a result nobody can use. The Austria
game in #107 degraded on every turn and still ran to the end.

## Decision

- A *turn* is a game year and a *season* is Spring, Fall or Winter (a *phase* is still the engine's
  phase name, e.g. `1901-FALL-MOVEMENT`).
- A power is *immobilized* in a season when it had at least one agent invocation (negotiation,
  orders, retreats, builds or diary) and every one of them degraded. A power with no invocation
  that season is not judged, and a salvaged order sheet, a blocked build or any valid message,
  order or diary entry counts as a response. Eliminated powers and the narrator are ignored.
- A season ends after its diary, so an `ImmobilizedCheck` Lambda runs after the Spring/Fall diary.
  There is no check after the Winter builds diary: that window holds only the builds diary for
  powers with nothing to build, so one flaky call would abort a healthy game (#137). The Winter
  frames roll into the next Spring window, because the cursor only advances when the check runs. It
  reads the frames written since its last run (a frame
  sequence cursor, because frame `phase` labels are not consistent within a season) and keeps
  per-power streaks on the game's META item.
- `timing.maxImmobilizedSeasons` consecutive immobilized seasons abort the game. The default is 1,
  `0` disables the check, and games stored without the field use the default.
- Every degraded reason counts. The `GAME_ABORTED` frame lists the failing stages and reasons so
  an infrastructure failure can be told apart from a model-quality failure.
- The abort reuses the `ABORTED` status. It writes a `GAME_ABORTED` frame and finalizes stats with
  `endReason = IMMOBILIZED_POWER`. No `GAME_END` frame is written, so the game has no standings and
  is excluded from scoring ([ADR 0010](0010-end-of-game-scoring-and-move-classification.md)).

## Consequences

- A broken power stops the game within one season instead of costing the whole run.
- A single bad season (for example a Bedrock outage) aborts a game at the default. Raising
  `maxImmobilizedSeasons` trades budget for tolerance.
- The check depends on the failure-handling reason codes being accurate. Misclassified infrastructure
  failures (see #127 and #128) would otherwise abort healthy games.
- Each game gains two Lambda invocations per year and one extra Choice per checked season.
