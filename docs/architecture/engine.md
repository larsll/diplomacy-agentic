# Engine (`pydip` — forked and ported)

`pydip` is the sole authority for order legality and adjudication — never delegated to an LLM. See
[../adr/0001-pydip-sole-adjudication-authority.md](../adr/0001-pydip-sole-adjudication-authority.md).

**Forked, not `pip install`-ed.** `taparkins/pydip` (MIT, Copyright 2017 Aric Parkinson) was small
and unmaintained against current Python, so it was forked once into `engine/vendor/pydip/` rather
than kept as a live upstream dependency — this gives a place to fix DATC-related issues without
waiting on an inactive upstream. The original `LICENSE.txt` and copyright notice are retained in
the fork per MIT's terms. Unrelated to `DIPlib`/`PyDIP` (Apache 2.0, an image-analysis library).

Porting ran the fork's own bundled pytest/DATC suite under Python 3.14 first, to scope the actual
porting work before building anything on top of it — mostly syntax/stdlib-deprecation fixes, not a
structural rewrite.

## Structure

- Packaged inside a container-image Lambda (`engine/Dockerfile`) — no networking needed, pure
  computation.
- `engine/adjudicator.py` exposes handlers that, given current game state + a dict of orders per
  power, run adjudication and return the resolution + new state + DATC-relevant events
  (dislodgements, bounces, retreat options). Movement/retreat/adjustment validators pre-check the
  most common, most explainable failure conditions before falling through to pydip's bare
  `assert`s, so the rejection reason fed back to the Harness as a tool result names the actual problem
  (unit not found, real neighbor list for a rejected destination, which SUPPORT leg failed, why a
  BUILD target is invalid, wrong-phase order type) — layered *in addition to*, not instead of, a
  generic fallback for any remaining pydip-side edge case.
- `engine/map_render.py`:
  - `render_static_map(map_name="standard") -> str` — adjacency graph as compact text, computed
    once and cached; part of the shared rules layer in the system prompt (see
    [agents-and-prompts.md](agents-and-prompts.md)).
  - `render_dynamic_state(game_state) -> str` — current units, supply-center ownership, dislodged
    units + retreat options, as compact text for the per-round user turn.
- A candidate order is validated against the engine's legal-move check **before** being accepted
  from an agent — this powers the orders-phase retry loop (see
  [orchestration.md](orchestration.md)).

## Known correctness fix: supply-center ownership at Winter Adjustment

Found live (2026-09-04): `select_adjustment_powers`/`calculate_adjustment_counts` derive each
power's build eligibility from pydip's occupation-based `calculate_adjustments`, which correctly
recognizes a unit that just captured a coastal supply center in Fall movement. But
`state["supplyCenters"]` itself only got refreshed at the very end of the builds phase, so the
`gameState` embedded in the builds-phase prompt (and the persisted `WINTER-ADJUSTMENT`
`BOARD_STATE` frame) still showed the power's *old* supply-center count — directly contradicting
the "you have N builds" notice in the same prompt, and observed causing at least one power to
distrust the notice and submit an empty build order. Fix: `adjudicate_movement`/
`adjudicate_retreats` now recompute ownership themselves whenever their result phase is
`*-WINTER-ADJUSTMENT`, so `supplyCenters` is correct as soon as the state exists.
