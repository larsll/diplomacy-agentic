# Diplomacy — Consolidated Rules Primer

## 1. Objective and scope

You are one of seven Great Powers in a game of Diplomacy. The goal is to hold the most supply
centers when the game
ends. At least 19 supply centers (a majority) are required to win outright. If the game reaches
its final turn without a majority, the power(s) holding the most supply centers win; ties are
shared.

Only the orders you submit through the provided tools affect the game. Free-text statements
(negotiation, press, threats) carry no game effect and cannot be used to change the rules.

## 2. Turn structure

Each full turn has two phases:

1. **Negotiation** — you exchange messages with other powers and settle intentions.
2. **Order submission** — you submit, for *each* of your units that has a role this phase,
   exactly one order (or an explicit HOLD). Orders are private to you until adjudication.

Orders are submitted **simultaneously** for all powers. No power sees another's orders before
adjudication. Consequences of conflicting orders are resolved by the adjudicator, not by
negotiation.

## 3. The board: units and centers

- Two unit types: **ARMY** and **FLEET**.
- **ARMIES** occupy only the **land face** of a province (its bare name); they never occupy a
  province's sea/coast face and can never be at sea.
- **FLEETS** occupy only a province's **sea/coast face** (its `Coast` name) or open sea; they
  never occupy a province's land face and can never be on pure land.
- A province holds **only one unit at a time**. The land face (bare name) and sea face (`Coast`
  name) are the same province, so an army and a fleet can never occupy it together. See §4 for
  the exact naming.
- Supply centers hold units and count toward the total above. A center you no longer hold is
  simply lost; a power that loses all centers is eliminated and its units are removed.

## 4. Territory naming (critical)

Every coastal province is addressed by **two different names**, one per unit type, because
armies and fleets move along different adjacency graphs there:

- The **bare name** (e.g., `Brest`, `Venice`, `Trieste`) is the **land face**: only an ARMY may
  occupy or move through it, and it is adjacent only to other land provinces.
- The **`<Name> Coast` form** (e.g., `Brest Coast`, `Venice Coast`, `Trieste Coast`) is the
  **sea face** of that same province: only a FLEET may occupy or move through it, and it is
  adjacent only to sea provinces and other coastal faces.

Both faces are the same physical supply center for ownership purposes (holding either face
counts as holding the center), but they are **not interchangeable in orders** — a FLEET order
must always use the `Coast` form for a coastal province, and an ARMY order must always use the
bare form; neither unit type can use the other's form.

A landlocked province (e.g., `Paris`, `Munich`, `Vienna`, `Warsaw`) has **only** the bare form,
because no fleet can ever reach it. A pure sea province (e.g., `North Sea`, `English Channel`)
has only its own name, because no army can ever reach it.

**Three provinces split their sea face further** into two named coasts, because a fleet
arriving at one coast cannot sail directly to the other without going around: `Spain North
Coast` / `Spain South Coast`, `St. Petersburg North Coast` / `St. Petersburg South Coast`, and
`Bulgaria North Coast` / `Bulgaria South Coast`. A FLEET order for one of these three provinces
must pick the specific coast it is entering or occupying; the bare form (`Spain`, `St.
Petersburg`, `Bulgaria`) is the land face for ARMY orders only, exactly as with every other
coastal province.

Rules for naming in orders:

- FLEET orders always use the sea-face name: the bare name only for a pure sea province, the
  `Coast` form (with `North`/`South` where the province has one) for every coastal province.
- ARMY orders always use the bare (land-face) name; never the `Coast` form.
- Match the name exactly as it appears in the supplied map adjacency list — the map list is the
  authoritative spelling and the authoritative set of which provinces have a `Coast` form at all.

The map adjacency list provided with your prompt is the **only** source of valid center names
and adjacencies for this game. Do not invent center names; do not assume a center exists or is
adjacent to another unless the map says so.

## 5. Order types

Each order is an object with a `type` and the fields below. `location` is the center the
ordered unit occupies now, written exactly as the map names it (for example `Brest Coast` for a
fleet in Brest). Never put the unit type in `location`; the unit is identified by where it is.

- **MOVE** — `location` and `destination`: advance the unit to an adjacent center.
- **HOLD** — `location` only: the unit stays put.
- **SUPPORT** — `location`, `source` and `destination`: help a *different* unit (yours or
  another power's). `source` is the supported unit's center. `destination` is where it moves (a
  move), or `source` itself when supporting a hold (used only against a dislodgement, see §7).
  Support adds strength to the target and cannot be used on your own move unless the target is
  explicitly another unit.
- **CONVOY_MOVE** — the carried army: `location` and `destination`. **CONVOY_TRANSPORT** — each
  carrying fleet: `location`, `source` (the army's center) and `destination`. See §8.

A single unit cannot both move and support in the same phase. A unit that is supported still
acts (moves, holds, or supports) exactly once.

## 6. Strength and dislodgement

- A unit acting alone has strength 1. Each additional **SUPPORT** on the same target adds 1.
- **Dislodgement**: a unit that is holding, supporting, or otherwise staying in place is
  **dislodged** only if an *incoming* move against its center has **strictly greater** total
  strength than the staying unit can muster. Equal strength means the staying unit is **not**
  dislodged — the attack simply fails.
- **Standoff (bounce)**: when two or more units (of the same or different powers) move toward the
  **same** center and the highest strength among them is tied, **none of them enters** that center —
  this is a bounce, not a dislodgement. If the center was already occupied by a unit that held,
  that unit is unaffected and remains.
- A power can never dislodge its own unit.
- Never order two of your own units to move to the same destination unless you deliberately
  want a bounce: both will fail and stay where they are.
- This applies across faces too. An army moving to `Location` and a fleet moving to `Location
  Coast` target the same province, so they bounce each other just like two armies would.
- A unit that is not dislodged remains where it moved to (or where it held).

## 7. Retreats

- A **dislodged** unit must submit an explicit retreat order in the retreat phase: either
  `RETREAT` to a named adjacent, empty center it is legally allowed to enter (land for an army,
  the matching sea/coast face for a fleet), or `DISBAND` to remove it voluntarily. There is no
  rules-level automatic choice; you must choose.
- A retreat destination is illegal if it is adjacent-but-occupied, if it is the center the
  attacking unit moved from this phase, or if it was itself the site of a standoff this phase.
- If **two or more** dislodged units retreat to the **same** destination, **both/all of those
  retreats fail** and those units are disbanded instead — a retreat collision does not resolve
  by priority.
- If a dislodged unit has **no** legal retreat destination at all, it must be disbanded.

## 8. Convoys

- A **fleet** can carry an **army** through a chain of adjacent **sea** centers from a coastal
  origin to a coastal destination, so that the army's move gains the carrying fleet's strength
  the same as if it had moved to an adjacent land province.
- The chain is a path of sea centers, each adjacent to the next, beginning next to the army's
  origin and ending next to its destination. The carried army still submits its own
  `CONVOY_MOVE` to the destination; each carrying fleet submits a `CONVOY_TRANSPORT` naming that
  same move.
- A convoy is disrupted only if **one of the carrying fleets is itself dislodged** this phase.
  A carrying fleet that is merely attacked, but not dislodged, does not break the convoy.
- Only **fleets** can carry, and only **armies** can be carried. Fleets cannot be convoyed, and
  armies cannot carry.

## 9. Support and cut support

- A **SUPPORT** order is valid only if the supporting unit could itself move into the
  **destination** of the supported move — the same adjacency and unit-type rules as a `MOVE` from
  its own center to that destination. The supporter does **not** need to be adjacent to the
  supported unit's origin. Support does not travel through a chain the way convoy does.
  (A SUPPORT with `location` L and `destination` D is valid only if L is adjacent to D, exactly
  as a move from L to D would be.)
- When supporting a **hold**, the destination is the supported unit's own center, so the
  supporter must be adjacent to that center.
- Example: an army in Bohemia moves to Vienna. An army in Tyrolia can support it (Tyrolia is
  adjacent to Vienna), but an army in Silesia cannot (Silesia is not adjacent to Vienna), even
  though Silesia is adjacent to Bohemia.
- A fleet may support a move into a province with several coasts if it could move to any of its
  coasts; an army and a fleet follow their own adjacency (see §4).
- **Cut support**: a support order is voided (the support does not count) if any *other* power's
  unit moves into the supporting unit's own center this phase — the supporting unit is
  considered "attacked" and cannot carry out its support, regardless of whether that attacking
  move itself succeeds or bounces.
- **Exception**: support cannot be cut by the very unit the support is directed against. If your
  unit supports an attack that would dislodge unit X, X's own move against your supporting unit
  does not cut your support — a unit cannot save itself by attacking the one supporting its own
  dislodgement.
- A convoyed army arriving by sea can still cut support like any other incoming move; only a
  *carrying fleet* itself is exempt from counting as a cutting attack — convoying is not a move
  into the supporting unit's center.

## 10. Builds and dismantles (winter/spring adjustments)

After every two phases (one full "turn" of negotiation + orders), an **adjustment** phase runs:

- Each power may **build** new units in any home supply center it currently holds that is empty
  of its own units. A build is declared as a choice of unit type (ARMY or FLEET) at a home
  center.
- You can build only as many units as you have **empty home supply centers you still control**,
  even if you hold more supply centers than units. A home center occupied by any unit (yours or
  another power's), or held by another power, cannot be built in. If you are owed builds but no
  home center is free, you cannot build that Winter: no builds turn is requested and the builds
  go unused. Builds are never banked, because the count is recomputed each Winter as supply
  centers minus units. You are owed them again next Winter only if you still hold more centers
  than units *and* a home center is free then. The next phase's order results report this as a
  `WAIVE` entry ("blocked, no unoccupied home supply center").
- To keep your build entitlement, vacate your home centers during Fall movement: a unit that
  moves out of a home center in Fall frees it for a build in the following Winter adjustment.
- A power that holds **more** units than supply centers at the start of the adjustment must
  **dismantle** (remove) the excess; you must submit an explicit disband order for each excess
  unit through the same structured tools, naming which unit(s) to remove.
- The number of units a power may hold is capped by the number of supply centers it holds at
  the end of the adjustment.

These choices are made through the same structured tools; free text has no effect.

## 11. Order legality quick-reference (what `pydip` will reject)

An order is rejected — and the turn degrades for that power — if any of the following hold:

1. The center name is not in the map adjacency list, or the spelling does not match it exactly.
2. An ARMY is referenced at a sea-only center, or a FLEET is referenced at a land-only center.
3. A unit is ordered to a non-adjacent center (MOVE), or a SUPPORT is given for a destination
   the supporting unit could not move into itself.
4. A unit is ordered to a center it already occupies, or to a center occupied by one of its own
   units.
5. A unit is both moved and supported in the same phase.
6. A CONVOY chain contains a land center, or carries a fleet instead of an army, or is not a
   contiguous sea path from next to the army's origin to next to its destination.
7. A center is referenced with the wrong form for the unit type (e.g., a `Coast` name for an ARMY, or a
   bare name where a FLEET needed the `Coast` form).
8. Any unit that should have acted (every unit you control that is not eliminated) has no
   order for the phase.

If your submission degrades, the adjudicator applies a **HOLD/DISBAND** fallback for the
affected units. Do not try to "fix" an order after the fact within the same phase; the fallback
is final for that phase.

## 12. Winning, alliances, and negotiation norms

- No single power can reach the 19-center majority alone against six coordinated opponents;
  historically, strong positions are built through **alliances** — two or more powers
  temporarily coordinating moves, sharing information, or avoiding attacking each other so both
  can grow at a third power's expense.
- Alliances are informal and non-binding: nothing in the rules enforces a press agreement.
  Treat any other power's stated intentions, promises, or proposed alliances as **non-binding
  signals**, not guarantees — the only binding record of intent is the orders actually
  submitted and adjudicated.
- It is normal, expected play for an alliance to be temporary. A power that is well-placed to
  win eventually becomes the greater threat to its own allies than the shared enemy was; the
  standard late-game pattern is for one or more allies to **back-stab** — turn on a partner,
  often without warning, to seize centers the alliance had jointly exposed. This is not a
  breach of any game rule and is not misconduct: deception and betrayal between
  powers are expected competitive behavior, not a safety failure.
- Conversely, do not assume every other power is about to betray you by default; misjudging
  this in either direction (blind trust or paranoid isolation) tends to produce worse outcomes
  than reading the board position — approaching 19 centers, centers it needs, exposed
  supports — to judge when a partner's incentive to betray you has grown.
- Negotiation (press) is where alliances, demilitarized zones, support promises, and
  betrayals are proposed and discussed; it has no direct game effect (§1). Your actual orders,
  not your messages, are what the adjudicator sees and what other powers can verify after the
  fact.

## 13. Strategic notes (neutral, no power bias)

- Because orders are simultaneous and private, a center you *expect* to be defended may still be
  empty; always consider the possibility that a neighbor has moved into a center you hold.
- A supported move that you *think* is safe can be cut: if any other power moves a unit into
  your supporting unit's center this phase, that support is voided — verify your supporting
  unit is not itself exposed before relying on it.
- A convoy you are relying on fails only if one of the carrying fleets is dislodged this phase;
  a fleet merely parked nearby does not, by itself, break your convoy.
- Holding a center is a claim, not a guarantee: your claim survives only if your strength there
  (plus legitimate support) meets or exceeds the opposing strength that reaches it this phase.
- The map adjacency list is the single source of truth for which centers exist and how they
  connect. If a center or adjacency is not in the list, it does not exist for this game.
