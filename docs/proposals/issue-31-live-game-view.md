# Proposal: Live Game View

Issue: #31, "Live in-game view should take advantage of the map and narration"

## Decision summary

Replace the running game's reverse-chronological flat feed with a live situation room:

- keep the current adjudicated board visible as the primary surface;
- make the current season and sub-phase persistently visible;
- promote the most recent narration into a briefing rather than leaving it in the event stream;
- group lower-level events into phase sections, with the newest activity expanded;
- update the map directly from authoritative `BOARD_STATE` frames.

The live view must not derive an authoritative game state from orders or resolutions in the browser. `pydip` remains the sole authority for order legality and adjudication.

## Current state

`Replay.tsx` separates a running game from a completed game. The completed-game grid already has useful structural ideas: a turn list, SVG map, details tabs, and the bottom score panel. The running-game branch, `LiveFrameFeed`, instead renders all frames in reverse sequence inside one `Live feed` container.

This makes the richest frames easy to miss:

- `NARRATION` is displayed as one event among many;
- `BOARD_STATE` effectively displays only its phase label;
- no map is present while a game runs;
- negotiation rounds, submissions, adjudication, retreats, and winter adjustments have no visual hierarchy.

The backend emits an authoritative `BOARD_STATE` alongside `RESOLUTION` immediately after movement adjudication. Board frames are also emitted at relevant phase boundaries. The existing polling path already appends newly persisted frames every four seconds, so no transport redesign is needed for the first version.

## Target experience

The game page should answer three questions without forcing the viewer to reconstruct the feed:

1. Where are we? The current season, phase, and live/paused state are always visible.
2. What changed? The map updates when a new adjudicated board arrives, and a concise change summary accompanies it.
3. Why does it matter? The latest narrator briefing is beside the map, while negotiations, orders, and resolution detail remain available on demand.

### Desktop layout

Use the existing full-width game page with a persistent context band followed by a two-column workspace:

```text
Game title / game status
Season and phase header, phase-progress control, live/paused control
----------------------------------------------------------------
Current board map                             Current briefing
Latest adjudication summary                   Narration summary
Key changes since prior board                 Selected event detail
----------------------------------------------------------------
Activity timeline / phase sections            Details tabs
Negotiation | Orders | Resolution | Notices   Negotiations | Orders | Adjudication
----------------------------------------------------------------
Existing bottom score-and-statistics split panel
```

The map column should remain visually dominant. The right rail should surface the latest `NARRATION` frame for the active season; before narration exists, it should show an explicit waiting state rather than stale prose. The activity timeline is an audit trail, not the primary reading path.

On narrow screens, stack the map, briefing, and activity sections in that order. Keep the phase header sticky and retain the score panel as the secondary inspection surface.

### Phase model

Present a normalized season model, derived from the existing phase strings, rather than exposing raw orchestration identifiers as the principal label:

- Spring: briefing, negotiation, orders, adjudication, retreats when needed
- Fall: briefing, negotiation, orders, adjudication, retreats when needed
- Winter: adjustments, diary, standings or game end

Show the concrete round below the main phase when applicable, for example `Negotiation, round 2 of 3`. This preserves precision without making `1901-SPRING-NEGOTIATION-R2` the headline.

Frames should be grouped by their shared phase. A newly observed phase opens automatically; prior phases collapse to a one-line summary containing its status, event count, and any degraded event. Selecting a prior phase should switch the map and briefing to the last board/narration known for that phase without stopping polling.

## Phase-awareness component evaluation

### Labeled Cloudscape Divider

A labeled `Divider` is appropriate inside the activity timeline. It can separate sections such as `Spring 1901 - Negotiation` and avoids repeating large headings for what is fundamentally event chronology.

It is not sufficient as the primary phase indicator:

- it is a passive, low-emphasis separator;
- it does not communicate the current position in a season;
- it cannot convey running, waiting, completed, degraded, or paused state;
- it disappears from view when the viewer scrolls away from the event boundary.

Recommendation: use labeled dividers only between grouped timeline sections.

### Cloudscape Steps

`Steps` is the best primary orientation aid when the current season has a stable, meaningful sequence. It makes the progression legible at a glance and allows the active phase to be visually distinct from completed and future phases.

A season's exact flow is conditional: retreats may be absent, and winter uses adjustments rather than movement. Model it as a concise, context-specific sequence rather than one universal list:

- Movement season: Briefing, Negotiate, Orders, Resolve, Retreats
- Winter: Adjustments, Diary, Standings

Use a compact horizontal `Steps` presentation on desktop. On mobile, use the active step and a compact progress affordance rather than forcing a crowded horizontal row. Future steps are an expected route, not a promise that a retreat will occur.

### Persistent header and status indicator

A persistent header is necessary regardless of the progress control. It should contain a human-readable phase label, a `StatusIndicator` for live/paused/completed/degraded state, and the latest update time. This is the durable anchor while viewers inspect the map or older events.

Recommendation: combine a persistent phase header with `StatusIndicator` and context-specific `Steps`. The header answers "where am I now?"; `Steps` answers "what is the current route through this season?"; labeled `Divider` keeps the timeline readable.

## Map evolution

### Data source

Treat `BOARD_STATE` as the only canonical input to the visual board. A `RESOLUTION` frame describes why a transition occurred; the following `BOARD_STATE` defines the resulting map. The client should pair the two for presentation, but use only the board frame to place units and color supply centers.

This is preferable to reconstructing boards in the browser from `ORDER_SUBMITTED` and `RESOLUTION` frames:

| Approach | Benefits | Risks | Recommendation |
| --- | --- | --- | --- |
| Authoritative board snapshots | Matches `pydip` exactly; resilient to supports, bounces, dislodgements, retreats, and adjustments; simple recovery after reconnect | Map changes only when a board snapshot is emitted | Adopt |
| Client reconstruction from orders/resolutions | Could preview an in-progress sequence | Duplicates adjudication semantics; can misrepresent simultaneous resolution; undermines the authority boundary | Reject for authoritative display |
| Additional authoritative snapshots from the engine | Gives more granular visual milestones | More frames and state-machine work; must define meaningful, adjudicated checkpoints | Consider only after the first version |

The current orchestration already writes a `RESOLUTION` frame and the resulting `BOARD_STATE` together after movement adjudication. That is sufficient for a truthful first release: render the new board directly at every adjudicated result and other board-emitting phase boundaries.

### Later enhancements: animation and adjudicated milestones

The first version deliberately renders each new board directly. A future animation may interpolate only between already-adjudicated snapshots and must describe the update as simultaneous adjudication, not a sequential replay of moves.

If users still need more frequent visual change, add named board milestones only after pydip has computed them. Examples could include a post-movement-adjudication snapshot, a post-retreat snapshot, and a post-adjustment snapshot. Each must be generated by the engine/orchestration path and persisted as a normal `BOARD_STATE`; the web client stays a renderer.

Do not emit board states for individual order submissions. Orders are intentions, may conflict, and are not an intermediate legal board.

## Narration and event flow

### Briefing

The latest `NARRATION` frame becomes the `Current briefing` surface beside the map. Render its overview and country-specific observations in a readable hierarchy. The current frame's summary should remain available when the active phase advances until the next narration is available, clearly labelled with the season it describes.

A failed narrator call should not leave a blank mystery. Use the existing reason-coded degraded signal to show that narration was unavailable while leaving map and timeline functionality intact.

### Activity timeline

Retain every frame for transparency, but make it secondary and structured:

- phase sections ordered chronologically, newest first;
- labeled dividers between sections;
- concise row summaries by default;
- expandable full content for messages, orders, resolutions, diary entries, and degraded events;
- a selected frame drives the detail rail and highlights its phase, without changing the board unless the selection is a board checkpoint;
- a `Follow live` state that automatically returns to the newest phase after a viewer inspects history.

Keep the existing content taxonomy for tabs: Narration and diaries, Negotiations, Orders, and Adjudication. In the live view, tabs act as filters over the selected phase's events rather than as four disconnected, page-level destinations.

### Score and notable events

Preserve the bottom split panel. Update its score from the currently displayed authoritative board, not an inferred state. Continue surfacing eliminations, game end, and degraded events as notable events. The phase header should also surface a nonintrusive degraded marker so a viewer does not need to open the score panel to learn that the current phase fell back.

## Delivery plan

1. Introduce a pure live-view projection layer that groups frames by phase, identifies the latest renderable board, pairs resolutions with following board frames, and derives the human-readable phase model. Unit test it with captured frame sequences.
2. Replace `LiveFrameFeed` with the phase header, map/briefing workspace, and grouped activity timeline. Reuse `ReplayMap`, existing narration rendering, tab mapping, and the split panel.
3. Render the latest authoritative board in the live workspace. Validate that an invalid or missing board falls back cleanly and never invents a unit position.
4. Add focused component tests for phase grouping, live polling updates, selection/follow-live behavior, narration failure, and missing-board fallbacks. Add visual checks for desktop and narrow layouts.
5. Review actual games. Only then decide whether additional authoritative board milestones are needed.

## Acceptance criteria

- During a running game, a viewer can see the latest authoritative map without waiting for completion.
- The current season and sub-phase remain visible while the viewer scrolls.
- A new authoritative board updates the map and produces a concise result summary.
- The most recent narrator output is prominent and tied to the season it describes.
- Events are grouped by phase; a flat unstructured reverse feed is no longer the primary experience.
- Missing, delayed, or degraded narration does not block viewing maps, scores, or events.
- The browser never adjudicates orders or treats submitted orders as a board state.
- Completed-game replay behavior remains intact.

## Risks and open questions

- The current polling cadence is four seconds. It is adequate for the initial experience but is not a real-time push channel. Preserve the view model so a future AppSync/WebSocket transport can supply the same frames without a UI redesign.
- A board frame's phase may be the post-adjudication state while narration describes the preceding season. The UI must show the described season explicitly rather than imply both refer to the same instant.
- SVG unit-marker mapping has existing missing-location handling. Transition logic must preserve that behavior and report unplaced units rather than silently dropping them.
- A user-visible definition of "latest" needs care while data arrives in batches: sequence order is authoritative, timestamps are explanatory.
