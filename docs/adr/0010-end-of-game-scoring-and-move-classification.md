# 10. End-of-game scoring is a deterministic engine scorecard; per-move records separate intent, complexity, outcome, and source

**Status:** Accepted (per-move-record contract implemented in bridge + engine; end-of-game scorecard deferred — see Issue #29)

## Context

The end-of-game model is under-defined. The only win conditions are solo (18 SCs), last power
standing, or the turn limit (`maxGameTurns`). At the turn limit the game is ranked purely by
supply-centre count (`compute_standings`) and a `GAME_END (TURN_LIMIT)` winner is declared. This
is a weak proxy: it gives no credit for kills, holds, relative growth, or diplomatic outcomes, and
with a low `maxGameTurns` the turn-limit check can fire before the per-season narration recaps the
final season.

To build any better scoring or per-mode efficiency statistics, we first need a stable, machine-
derived description of each move: what it was *for* (defensive vs offensive), how *complex* it
was (how many units and powers it coordinates), and what actually *happened* to it (succeeded,
bounced, dislodged, support exchanged). These facts are independent: an offensive support aimed at
a bouncing move is still offensive and still as complex as it was, even though it failed. The record also has to distinguish orders that were rejected before adjudication (invalid)
from orders the engine silently defaults when the agent omits a unit — currently `HOLD` — so that
neither contaminates the agent's statistics.

## Decision

Every submitted order — and every order the engine fills in for an omitted unit — is recorded as a
per-move record with **four orthogonal attributes** plus a small set of boolean relation flags:

```
attributedTo:   AGENT | SYSTEM_DEFAULT
classification: OFFENSIVE | DEFENSIVE | UNKNOWN
complexity:     LOW | MEDIUM | HIGH
outcome:        SUCCEEDED | FAILED | INVALID

flags:          dislodged_enemy, dislodged_by_enemy, support_received, support_provided
```

`attributedTo` is the attribution key. It is distinct from `source`, which on SUPPORT and
CONVOY_TRANSPORT records is the supported or convoyed territory (see below).

Every movement-phase record also carries `unitType` (`ARMY | FLEET`), the ordered unit's type read
by the engine from the pre-move board. The engine overwrites any `unitType` the agent supplied, so
the field is authoritative; records written before this was introduced may carry an unchecked agent
value or none at all.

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

**Complexity is a function of the submitted order graph only — of coordination, never of the
resolved outcome.** It captures how much a single move depends on other units and powers: an
independent `MOVE` or `HOLD` is one unit acting alone; a `MOVE` with a `SUPPORT` is two units
coordinated; a convoy or a move with two supports is three. It is computable before adjudication
and is well-defined even for orders whose effect is nullified, for the same reason classification
is. Complexity is *relational* (unlike classification, which reads one order in isolation): it
needs the per-power order list to find which orders reference each other. A `SUPPORT` or
`CONVOY_TRANSPORT` references a mover via its `source` field (the supported/convoyed unit's
territory), and a mover is referenced by every such order whose `source` points at its own
`location`.

Complexity is **LOW**, **MEDIUM**, or **HIGH**:

- **LOW** — the move is an independent `MOVE` or `HOLD`: exactly one piece, no cross-power
  coordination.
- **MEDIUM** — a move that coordinates exactly two pieces *within a single power*: a `MOVE`
  with one `SUPPORT` (offensive or defensive support), or a `CONVOY_MOVE` with one
  `CONVOY_TRANSPORT`.
- **HIGH** — a move that coordinates more than two pieces (a `MOVE` with two `SUPPORT`s, a
  `CONVOY_MOVE` with two or more `CONVOY_TRANSPORT`s, a `SUPPORT` supporting another `SUPPORT`),
  **or** any move that involves *cross-power collaboration*: the move is supported or convoyed
  by a unit of another power, or a unit of the move's power is supporting or convoying a unit of
  another power.

Cross-power collaboration is HIGH regardless of piece count — even a lone `MOVE` supported by a
foreign `SUPPORT` is HIGH, because it is a two-power dependency, not just a two-piece one.
Complexity is assigned to every order in a move-group: the `MOVE` and its `SUPPORT`(s) share the
same complexity, and the `CONVOY_MOVE` and its `CONVOY_TRANSPORT`(s) share the same complexity.
A `SUPPORT` of a hold (where the supported unit's own order is the engine's default `HOLD`) is
still MEDIUM — the coordination is real even though one side is a silent default.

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
adjustments). Such records carry `attributedTo: SYSTEM_DEFAULT` and are still classified (a defaulted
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
- Outcomes are stamped where they are produced: for **rejected** entries, `outcome: "INVALID"` at
  the validation layer (alongside the existing `{order, error}` per-order results); for **adjudicated**
  orders, the engine's existing human-readable `result` string (`"succeeded"` / `"failed"` /
  `"held"` / `"disbanded"` / ...) in the `orderOutcomes` produced by `engine/adjudicator/movement.py`,
  `engine/adjudicator/retreats.py`, and `engine/adjudicator/adjustments.py` **is** the outcome.
  The engine already produces these strings today; we do not add a parallel normalized field.
- The engine's silent defaults (default-hold in movement, and analogous defaults in retreats and
  winter adjustments) must be surfaced as `SYSTEM_DEFAULT` per-move records rather than remaining
  invisible, so replays, audits, and statistics see them.
- Scoring/efficiency stats are an aggregation *over a game* (standings + orchestration + the
  `GAME_END` frame), distinct from the per-move records. The aggregation can change (new weights,
  new metrics) without changing what the engine records per move.
- The scorecard shape, whether a "season finale" narration always fires before `GAME_END`, and
  whether the Winter build phase is folded into scoring are **open** (see Issue #29) and will be
  decided before implementation.

## Implementation requirements

The following is the required persistence contract. It closes a gap where the engine can classify
an individually invalid movement order during partial validation, but the turn handler currently
persists only its error text or discards the attempted order entirely after an all-invalid sheet.

- `validate_orders_partial` remains the sole producer of a movement order's `classification`.
  It must return the original order, validation error, and classification for every candidate,
  including invalid candidates. The agent bridge must preserve this engine result; it must not
  reimplement classification heuristics.
- A rejected agent order must be persisted in the phase's `DEGRADED_EVENT`, including for an
  all-invalid sheet that falls back to holds. Each rejected entry must have this shape:

  ```
  {
    "order": { ...original submitted order... },
    "reason": "...engine validation error...",
    "attributedTo": "AGENT",
    "classification": "OFFENSIVE | DEFENSIVE | UNKNOWN",
    "outcome": "INVALID"
  }
  ```

  A partially salvaged sheet continues to use `fallback: "SALVAGE"`; a fully rejected sheet uses
  its existing fallback (`HOLD` for movement, `DISBAND` for retreat/build). Both must retain the
  rejected entries. The aggregate `reason: "ILLEGAL_ORDER"` and human-readable `detail` remain
  for compatibility, but must not be the only audit record.
- Every order accepted for adjudication must be emitted in the ordinary `RESOLUTION` payload with
`attributedTo: "AGENT"` and its engine-derived classification. The engine's existing human-readable
  `result` string (e.g. `"succeeded"`, `"failed"`, `"held"`) **is** the outcome for adjudicated
  orders — no separate normalized `outcome` field is added. The `outcome: "INVALID"` /
  `SUCCEEDED` / `FAILED` vocabulary applies only to **rejected** entries (see above), which the
  engine never adjudicated and therefore never produced a `result` string for.
- Every unit action created by the rules rather than accepted from an agent must be emitted in the
  ordinary `RESOLUTION` payload as a distinct `attributedTo: "SYSTEM_DEFAULT"` record. A defaulted
  movement hold is `classification: "DEFENSIVE"`; defaults in retreat and adjustment phases are
  `classification: "UNKNOWN"` until this ADR defines phase-specific intent rules. An invalid
  agent order and its resulting default must remain two records, never be collapsed.
- Retreat and adjustment records must explicitly carry `classification: "UNKNOWN"` rather than
  omitting the field. Their attribution and normalized outcome follow the same contract above.
- This applies only to newly written frames. Existing all-invalid frames cannot be backfilled
  reliably because their original submitted orders were not persisted.

Required tests:

- Engine partial validation stamps legal and illegal movement candidates with classification,
  including malformed candidates that are `UNKNOWN`.
- A partially illegal sheet persists both its salvaged agent records and rejected
  `AGENT/*/INVALID` records.
- A fully illegal sheet persists every rejected `AGENT/*/INVALID` record before returning its
  fallback; no attempted order may disappear behind the aggregate degradation detail.
- Omitted or fallback movement units create separate `SYSTEM_DEFAULT/DEFENSIVE` records.
- Every movement record (agent and `SYSTEM_DEFAULT`) carries the board's `unitType`, overriding an
  agent-supplied value.
- Retreat and adjustment outcomes include `SYSTEM_DEFAULT` or `AGENT` attribution as applicable and
  always include `classification: UNKNOWN`.

## Open questions (deferred to Issue #29 discussion)

- Exact scorecard fields and any weighted contributions (kills / holds-over-time / growth rate).
- Whether a final "season finale" narration always fires before `GAME_END` when the turn-limit ends
  the game mid-season.
- Whether the Winter build phase remains purely rules-based or is folded into scoring.
