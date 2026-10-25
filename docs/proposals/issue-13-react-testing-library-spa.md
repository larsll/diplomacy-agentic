# Proposal: React Testing Library coverage for the SPA

Issue: #13, "Add React Testing Library tests for the SPA"

## Decision summary

Give the Cloudscape SPA under `web/` a consistent, idiomatic DOM-testing story on
top of the vitest setup that already exists:

- adopt `@testing-library/react` (v16), `@testing-library/user-event` (v14), and
  `@testing-library/jest-dom` (v6) as the standard for component tests;
- wire `@testing-library/jest-dom/vitest` in via a single vitest `setupFiles` entry so
  `toBeInTheDocument`, `toBeDisabled`, `toBeEnabled`, etc. are available everywhere;
- keep Cloudscape's own `test-utils/dom` wrapper for queries that map more naturally to
  the framework (tables, property filters, segmented controls) rather than raw `textContent`;
- seed a small set of component tests for the pages and components that currently have
  **no** DOM-level coverage: `PowerBadge`, `Scoreboard`, `GamesList`.

The existing `replayMapSvg.test.ts` / `replayFrameHelpers.test.ts` (pure helper +
visual regression) stay as-is. They remain correct, and migrating them to RTL is
follow-up work, not a blocker for this change.

The existing `LiveView.test.tsx` was the one DOM-level test in the suite, hand-rolled
with raw `createRoot` + `act` + Cloudscape test-utils. It **is migrated** in this
change to the same `render` + `userEvent` convention (see "Initial implementation").

`pydip` remains the sole authority for order legality and adjudication (ADR 0001); no
game-state logic is being changed or re-derived in the browser by this work.

## Current state

The `web` package already runs vitest in CI (`.github/workflows/ci.yml`, `web` job →
`npm test`) and has 57 passing tests spread across:

| File | Kind |
|---|---|
| `src/api.test.ts` | Pure logic (401 handling) |
| `src/auth.test.ts` | Pure logic (session token plumbing) |
| `src/liveView.test.ts` | Pure helpers (frame dedupe, cost aggregation) |
| `src/components/replayFrameHelpers.test.ts` | Pure helpers |
| `src/components/replayMapSvg.test.ts` | Visual regression (resvg + pixelmatch) |
| `src/pages/Replay.test.tsx` | One pure-helper test (`summarizeOrderStatistics`) |
| `src/pages/LiveView.test.tsx` | **DOM** test — raw `createRoot`/`act` (now migrated to `render` + `userEvent` in this change), Cloudscape `test-utils/dom`, `vi.useFakeTimers` |

So the issue's premise — "only `tsc`/`eslint` gate changes there" — is **stale**: vitest
has already been introduced, and one DOM-level test file exists. What is actually missing:

1. **No shared DOM-testing convention.** The single DOM test hand-rolled
   `createRoot` + `act` + a bespoke `click(text)` helper. Every subsequent DOM test
   would duplicate that boilerplate — the convention this change introduces
   (`render` + `screen` + `userEvent`) replaces it.
2. **No React Testing Library.** No `render`, `screen`, `userEvent`, or `jest-dom`
   matchers; no `setupFiles` entry. `@testing-library/*` is not in `devDependencies`.
3. **No component tests** for `GamesList`, `NewGame`, `Scoreboard`, `PowerBadge`, or
   `scoreStatisticsPanel`.

## Target

A `web/src/**.test.tsx` file that a contributor can write without thinking about
`createRoot`, `act`, or Cloudscape wrapper plumbing. Concretely, an idiomatic component
test should read like:

```tsx
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

it("shows the empty state when there are no games", async () => {
  vi.mocked(listGames).mockResolvedValue({ games: [], nextCursor: undefined });
  render(<GamesList />);
  expect(await screen.findByText(/No games yet/)).toBeInTheDocument();
});
```

That is the convention this change establishes, demonstrated by three new files.

## Approach

### Dependencies

Three new dev dependencies (installed with `npm install -D`):

- `@testing-library/react@^16.3.3` — React 19 + `react-dom/client` aware.
- `@testing-library/user-event@^14.6.8` — realistic user interactions (click, type, …).
- `@testing-library/jest-dom@^6.9.1` — readable matchers (`toBeInTheDocument`,
  `toBeDisabled`, `toBeEnabled`, `toHaveTextContent`, …).

`@testing-library/react` peers against `@testing-library/dom`, which it pulls in itself;
`vitest`'s `environment: "jsdom"` is already configured. No new `@types/*` packages are
required because the RTL packages ship their own types.

### vitest config

Add a single `setupFiles` entry pointing at `web/src/test/setup.ts`:

```ts
// web/src/test/setup.ts
import "@testing-library/jest-dom/vitest";

// LiveView.test.tsx calls act() directly around each fake-timer advance.
// React only honours act() when IS_REACT_ACT_ENVIRONMENT is set — RTL's
// render() sets it for its own calls, but not for the standalone act()
// invocations used to drive the polling loop, so set it globally here.
(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;
```

This is the canonical way to register jest-dom matchers with vitest (the `/vitest` entry
point installs the matchers on `expect` for both `expect` and `chai`). It is loaded once
per test file, before tests run, and does not touch global scope otherwise.

### Component tests (initial coverage)

**`web/src/components/powerBadge.test.tsx`** — the smallest, pure, presentational
component in the SPA. Three cases:

- renders the power label;
- applies the palette background and color for a known power (assert
  `style.background` and `style.color` are set — jsdom normalizes `#000000` to
  `rgb(0, 0, 0)`, so we assert non-empty rather than against the hex literal);
- falls back to an unstyled badge for an unknown power.

**`web/src/pages/Scoreboard.test.tsx`** — a real page with data fetching, table rendering,
and derived standings. Mocks `getFrames`; wraps in `MemoryRouter`/`Routes` for
`useParams`. Four cases:

- renders a per-phase supply-center table with one column per power (scoped to the
  first table via `findAllTables()[0]` because power names also appear in the
  degraded table's header cells);
- aggregates `DEGRADED_EVENT` frames into **one row per power** and reflects
  per-reason counts in the right column (two `ILLEGAL_ORDER` events for FRANCE →
  `2` in the illegal-orders cell);
- shows the "No degraded events recorded." empty state when the degraded table is
  empty;
- (removed from the initial pass) a fetch-failure case was attempted but the
  component's `load()` effect has **no** `.catch`, so the rejection is unhandled
  today — see the Follow-up note below.

**`web/src/pages/GamesList.test.tsx`** — the most interactive page (collection hooks,
property filter, delete flow with `window.confirm`, navigation). Mocks `listGames` /
`deleteGame` and `useNavigate`. Six cases:

- renders loaded games with their status and spend;
- shows the "No games yet" empty state;
- surfaces a fetch failure in the `StatusIndicator`;
- navigates to `/games/:gameId` when a game link is followed;
- enables the Delete action only after a row is selected, then calls
  `deleteGame` and confirms via `window.confirm` (mocked to `true`);
- does **not** call `deleteGame` when the confirmation is dismissed.

The row-selection interaction uses Cloudscape's `test-utils/dom` TableWrapper API —
`findTable().findRowSelectionArea(1)` — because the selection checkbox is Cloudscape-internal.
This is a pragmatic mix: RTL for the human-visible behaviour, Cloudscape wrapper for the
framework-specific internals. That's the pattern the rest of the suite should follow.

### What this change intentionally does *not* do

- It does **not** add tests for `NewGame` or `scoreStatisticsPanel`. Both are
  meaningfully harder (multi-field form + submit flow, and tabs + tables + `liveView.ts`
  aggregation respectively), and both would benefit from a shared "render page with
  mocked API" helper that we should extract once we have more examples to inform it.
- It does **not** add visual-regression (screenshot) tests. The existing
  `replayMapSvg.test.ts` already covers the one surface where pixel-level fidelity
  matters.
- It does **not** change the CI workflow. The `web` job already runs `npm test`, which
  now picks up the new files automatically. No new steps, no new secrets, no `prod`-namespace
  involvement.
- It does **not** touch `cdk/`, `.github/workflows/`, or any ADR.

## Initial implementation

Landed in this PR:

- `web/package.json` / `web/package-lock.json` — three new dev dependencies.
- `web/vitest.config.ts` — `setupFiles: ["./src/test/setup.ts"]`.
- `web/src/test/setup.ts` — `import "@testing-library/jest-dom/vitest";` and
  `globalThis.IS_REACT_ACT_ENVIRONMENT = true` (needed because `LiveView.test.tsx`
  calls `act()` directly for timer-advancing polls, which React requires to be marked
  as running inside a test environment).
- `web/src/components/powerBadge.test.tsx` — 3 tests.
- `web/src/pages/Scoreboard.test.tsx` — 3 tests.
- `web/src/pages/GamesList.test.tsx` — 6 tests.
- `web/src/pages/LiveView.test.tsx` — migrated from raw `createRoot`/`act` to `render`
  + `userEvent`; same 11 tests, unchanged coverage.

Baseline before change: **7 test files, 57 tests** (all passing).
After change: **10 test files, 69 tests** (all passing), with `tsc -b` clean and
`eslint .` clean.

## Validation

Run in `web/`:

```sh
npm test          # vitest run  →  10 files, 69 tests, 0 failures
npx tsc -b        # clean
npx eslint .      # clean
```

CI's `web` job (`npm test` after `npm install`) picks up the new tests without any
workflow change. The three new tests files are all in `src/**` and match the existing
`include: ["src/**/*.test.{ts,tsx}"]` glob, so they run in the same vitest pool as the
existing ones.

## Follow-up work (explicitly not in this change)

1. **`NewGame.tsx`** — the create-game form: model selection per power, prompt
   overrides, budget, and the `createGame` submit. Needs a "render page with mocked
   API + navigate mock" helper; extract that helper once the pattern is well-worn.
2. **`scoreStatisticsPanel.tsx`** — the shared Score / Notable / Orders / Usage tabs
   panel. Needs a shared fixture for `BoardPayload` + a set of frames (one per phase
   type) and exercises `liveView.ts`'s `aggregateTokenUsage` and
   `calculateTokenUsageCost` at the component level, not just the unit level.
3. **`replayParts.tsx`** — the phase-detail parts (Narration / Negotiation / Orders /
   Resolution / Adjustments panels). Currently only exercised transitively through
   `LiveView.test.tsx`; a dedicated test file would pin their rendering invariants
   directly.
4. **`Scoreboard` fetch-failure handling** — the `load()` effect in
   `web/src/pages/Scoreboard.tsx` does not attach a `.catch`, so a rejected
   `getFrames` today produces an unhandled promise rejection and no error UI. The
   component currently has no way to surface a load error to the user (contrast with
   `GamesList`, which has `StatusIndicator type="error"`). Either (a) add a `.catch`
   and an error `StatusIndicator` in the component, or (b) add a test that documents
   and enshrines the current "silent" behaviour and file an issue to fix it. (a) is
   the right fix; it's out of scope for a tests-only change but should be tracked.
5. **`SplitPanelProvider` / `splitPanelContext`** — low value to test directly
   (they're a thin wrapper around React context); the consumer tests in
   `LiveView.test.tsx` already cover the panel content. Skip.

## Risks and mitigations

- **jsdom style normalisation** (e.g. `#000000` → `rgb(0, 0, 0)`): mitigated by
  asserting on presence / non-emptiness rather than exact hex, and by using
  Cloudscape `test-utils/dom` wrappers where a semantic query is cleaner than a
  style assertion.
- **Cloudscape heading duplication** (headings are mirrored into an ARIA region, so
  `getByText` can match two nodes): mitigated with `findAllByText` for waits and
  scoped queries (`findAllTables()[N]`, `findColumnHeaders()`) instead of
  `screen.getByText` for anything that appears in more than one place.
- **Mocking `useNavigate`**: done at the module boundary (`vi.mock("react-router-dom")`)
  rather than by spying on the hook, so it stays accurate if the import source changes.
- **`window.confirm`**: spied on per-test with `vi.spyOn(window, "confirm")` and
  restored with `vi.restoreAllMocks()` inside each test to avoid leaking between tests.
- **`vi.useFakeTimers` + RTL**: `render()` does not set `IS_REACT_ACT_ENVIRONMENT`,
  so standalone `act()` calls (used to drive the polling loop) need it set globally —
  done in `web/src/test/setup.ts`. Also, under fake timers `findBy*`/`waitFor` hang;
  use synchronous queries after `await act(async () => { await vi.advanceTimersByTimeAsync(N); })`,
  and wire up `userEvent.setup({ advanceTimers: vi.advanceTimersByTime })`.

## Non-goals

- No refactor of the SPA itself. The only production-file change is the `setupFiles`
  entry in `vitest.config.ts`.
- No new CI job, no new workflow steps, no `cdk/` change, no `.github/workflows/`
  change, no `prod`-namespace impact.
- No change to `pydip`'s authority over order legality or adjudication (ADR 0001).

## Acceptance criteria

- [x] `web/src/components/powerBadge.test.tsx` — 3 passing tests.
- [x] `web/src/pages/Scoreboard.test.tsx` — 3 passing tests (table, degraded aggregation,
      empty state).
- [x] `web/src/pages/GamesList.test.tsx` — 6 passing tests (list, empty, error, navigate,
      delete-confirm, delete-cancel).
- [x] `@testing-library/react`, `@testing-library/user-event`, `@testing-library/jest-dom`
      added as dev dependencies.
- [x] `web/vitest.config.ts` wires in `setupFiles: ["./src/test/setup.ts"]`.
- [x] `web/src/test/setup.ts` registers `@testing-library/jest-dom/vitest` and sets
      `IS_REACT_ACT_ENVIRONMENT` for the standalone `act()` calls used to drive the
      `LiveView` polling loop.
- [x] `web/src/pages/LiveView.test.tsx` migrated from raw `createRoot`/`act` to
      `render` + `userEvent`; all 11 tests still pass with unchanged coverage.
- [x] `npm test`, `npx tsc -b`, `npx eslint .` all green in `web/`.
- [ ] CI's `web` job picks up the new tests automatically (no workflow change needed).
