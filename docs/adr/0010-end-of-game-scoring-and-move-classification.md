# 10. End-of-game scoring is a deterministic engine scorecard; per-move records separate intent, outcome, and source

**Status:** Accepted (design decision, pre-implementation — see Issue #29)

## Context

The end-of-game model is under-defined. The only win conditions are solo (18 SCs), last power
standing, or the turn limit (`maxGameTurns`). At the turn limit the game is ranked purely by
supply-centre count (`compute_standings`) and a `GAME_END (TURN_LIMIT)` winner is declared. This
is a weak proxy: it gives no credit for kills, holds, relative growth, or diplomatic outcomes, and
with a low `maxGameTurns` the turn-limit check can fire before the per-season narration recaps the
final season.

To build any better scoring or per-mode efficiency statistics, we first need a stable, machine-
derived description of each move: what it was *for* (defensive vs offensive) and what actually
*happened* to it (succeeded, bounced, dislodged, support exchanged). These two facts are
independent: an offensive support aimed at a bouncing move is still offensive, even though it
failed. The record also has to distinguish orders that were rejected before adjudication (invalid)
from orders the engine silently defaults when the agent omits a unit — currently `HOLD` — so that
neither contaminates the agent's statistics.

## Decision

Every submitted order — and every order the engine fills in for an omitted unit — is recorded as a
per-move record with **three orthogonal attributes** plus a small set of boolean relation flags:

```
source:         AGENT | SYSTEM_DEFAULT
classification: OFFENSIVE | DEFENSIVE | UNKNOWN
outcome:        SUCCEEDED | FAILED | INVALID

flags:          dislodged_enemy, dislodged_by_enemy, support_received, support_provided
```

**Classification is a function of the submitted order graph only — of intent, never of the
resolved outcome.** It is computable before adjudication and is well-defined even for orders whose
effect is nullified (bounced moves, cut supports, disrupted convoys). An order is:

- **Defensive** if it is part of keeping a unit where it is: `HOLD`, or `SUPPORT` of a hold.
- **Offensive** if it is part of moving a unit to a new location: `MOVE`, `CONVOY_MOVE`,
  `CONVOY_TRANSPORT`, or `SUPPORT` of a move. A convoy is always tied to a `CONVOY_MOVE`
  (a land unit crossing water) and can never convoy a hold, so its intent is offensive.

For a `SUPPORT` order this reduces to a syntactic check on the SUPPORT order itself: a support is
offensive iff its destination differs from the supported unit's current location (i.e. it points at
the supported unit's move destination), and defensive iff they are equal (the supported unit is
holding). A destination-less support is a hold-support by the rules — omitting the destination is
the standard way of writing "support this unit to hold" — so it is also defensive, and its intent
is still decidable. Equivalently and more directly: a support is offensive iff the supported
unit's own submitted order is `MOVE`/`CONVOY_MOVE`, defensive iff it is `HOLD`/`SUPPORT`/
`CONVOY_TRANSPORT`. The two characterizations always agree on legal orders. When an order is
malformed in a way that hides its target (e.g. a `SUPPORT` naming a nonexistent unit), intent is
undecidable and the record carries `classification: UNKNOWN` rather than a forced guess.

**Outcome is exactly one of three values**, reflecting which layer processed the order:

- **SUCCEEDED** — a move completed, an offensive support's target moved, or a convoyed piece
  arrived.
- **FAILED** — the order was legal but the board did not cooperate: a move bounced, a
  support/convoy was cut.
- **INVALID** — the order was rejected at the validation layer and never reached adjudication.

SUCCEEDED and FAILED are mutually exclusive with INVALID by construction (validation precedes
adjudication), and both are orthogonal to classification: `{ OFFENSIVE, INVALID }` is as
legitimate as `{ OFFENSIVE, FAILED }` — a failed offensive order and an illegal offensive order
are different facts about the agent.

**Source records who produced the order.** The engine currently fills silent defaults for omitted
units (a `HOLD` in `adjudicate_movement`; analogous defaults exist for retreats and winter
adjustments). Such records carry `source: SYSTEM_DEFAULT` and are still classified (a defaulted
hold is DEFENSIVE). A unit whose agent order was INVALID in the same adjudication is also
replaced by a SYSTEM_DEFAULT hold; the record carries **both** entries — the agent's attempt
(`{ AGENT, OFFENSIVE, INVALID }`) and the engine's fallback (`{ SYSTEM_DEFAULT, DEFENSIVE,
SUCCEEDED }`) — as two distinct records for one unit, one turn, never merged.

**Statistics separate the layers.** Agent-attributed metrics exclude `SYSTEM_DEFAULT` records:

- **Order-acceptance rate** = legal / (legal + INVALID), over AGENT records — how often the
  agent submits a legal order.
- **Adjudication efficiency** = SUCCEEDED / (SUCCEEDED + FAILED), over AGENT records — when the
  agent does something legal, how often it lands.
- **Omission rate** = SYSTEM_DEFAULT records / total units — how often the agent skips a unit
  entirely.

Mixing INVALID into the efficiency denominator would conflate board luck with illegality; crediting
SYSTEM_DEFAULT holds as the agent's defensive orders would fabricate intent. One signal, one
meaning (see [0009](0009-degraded-and-compliance-are-one-signal.md)).

**The end-of-game scorecard is a deterministic engine computation.** It is a fixed aggregation over
the accumulated per-move classification/outcome records (plus final supply-centre counts), produced
by the engine (`engine/adjudicator/standings.py`) into a single `GAME_END` scorecard frame. No LLM
participates in scoring, in keeping with
[0001-pydip-sole-adjudication-authority.md](0001-pydip-sole-adjudication-authority.md).

## Consequences

- Classification belongs in the engine and is computed at order-parse / pre-adjudication time over
  the command map — it never inspects `resolutions` or post-resolution state. This keeps it stable,
  testable against the DATC suite, and independent of adjudication internals.
- Outcome values are stamped where they are produced: `INVALID` at the validation layer (alongside
  the existing `{order, error}` per-order results), `SUCCEEDED`/`FAILED` in the adjudicator's
  outcome pass alongside the existing `orderOutcomes` produced by `engine/adjudicator/movement.py`.
  Both ride on the same per-order structure, never a parallel one.
- The engine's silent defaults (default-hold in movement, and analogous defaults in retreats and
  winter adjustments) must be surfaced as `SYSTEM_DEFAULT` per-move records rather than remaining
  invisible, so replays, audits, and statistics see them.
- Scoring/efficiency stats are an aggregation *over a game* (standings + orchestration + the
  `GAME_END` frame), distinct from the per-move records. The aggregation can change (new weights,
  new metrics) without changing what the engine records per move.
- The scorecard shape, whether a "season finale" narration always fires before `GAME_END`, and
  whether the Winter build phase is folded into scoring are **open** (see Issue #29) and will be
  decided before implementation.

## Open questions (deferred to Issue #29 discussion)

- Exact scorecard fields and any weighted contributions (kills / holds-over-time / growth rate).
- Whether a final "season finale" narration always fires before `GAME_END` when the turn-limit ends
  the game mid-season.
- Whether the Winter build phase remains purely rules-based or is folded into scoring.
