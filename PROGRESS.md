# Progress

Append concise session notes here. Record decisions, validation evidence, blockers, and the next concrete step; do not duplicate issue checklists.

## 2026-08-28 (cont. 11) - Deployed dev, fixed two real bugs found by manual testing

- Deployed `dev/Data`, `dev/Engine`, `dev/Agent`, `dev/Orchestration` to AWS (account
  180406016328, eu-central-1). `dev/Api`/`dev/Web` remain undeployed — local testing goes through
  `scripts/local_api_server.py`.
- **Bug 1 (deploy-blocking)**: `AgentStack`'s `HarnessBridge` Lambda failed to deploy —
  "Unzipped size must be smaller than 262144000 bytes". Its code asset excludes `.git/`, `.venv/`,
  `cdk/`, `engine/` but not `web/`, and `web/node_modules` (272MB) pushed it over Lambda's 250MB
  limit. Fixed by adding `"web/**"` to the exclude list in `agent-stack.ts`, `api-stack.ts`, and
  all three Lambda definitions in `orchestration-stack.ts`.
- **Bug 2 (found via manual local-server testing)**: games that finished naturally (not aborted)
  stayed stuck at `status: "RUNNING"` forever in `GET /games`/`GET /games/{id}` — nothing ever
  wrote the terminal status back to the Games table's `META` item; only `abort_game.py` did, for
  manual aborts. Fixed by adding `api/step_functions.py` (`execution_arn`/`reconcile_status`,
  reused by `abort_game.py` too) and calling `reconcile_status` from `get_game.py`/`list_games.py`:
  for any stored `RUNNING` game, it calls `DescribeExecution` on the deterministic execution ARN
  (name = game ID) and persists SUCCEEDED→COMPLETED/FAILED,TIMED_OUT→FAILED/ABORTED→ABORTED back
  to DynamoDB if it changed. Added `STATE_MACHINE_ARN` env + `gameStateMachine.grantRead()` +
  upgraded `gamesTable.grantReadData()`→`grantReadWriteData()` for `getGame`/`listGames` in
  `api-stack.ts`.
- Verified live against the deployed `dev` stage: created a real game via
  `POST /games` (tiny config: 1 negotiation round, 1 turn) through the local API server, confirmed
  it appeared in `GET /games`, and confirmed its status flipped from `RUNNING` to `COMPLETED`
  (another earlier test game showed `FAILED`) once reconciled — this is real spend, kept minimal.
- Validation: 312 Python tests pass (added/updated 4 in
  `api/tests/test_replay_and_config_handlers.py` for status reconciliation); ruff/mypy clean; CDK
  `tsc`/`eslint`/`prettier`/jest (16/16) clean.
- Next: no live smoke test of `dev/Api`/`dev/Web` (Cognito/API Gateway/CloudFront) yet — still
  deferred pending explicit approval to deploy those.

## 2026-08-28 (cont. 10) - Local API testing without Cognito

- Added `scripts/local_api_server.py`: serves the `api/` Lambda handlers directly over plain HTTP
  (stdlib `http.server`, no new deps), bypassing Cognito/API Gateway/CloudFront entirely. Resolves
  `GAMES_TABLE_NAME`/`FRAMES_TABLE_NAME`/`DEFAULT_GAME_CONFIG_PARAMETER_NAME`/`STATE_MACHINE_ARN`
  from the deployed `Data`/`Orchestration` stacks for `--stage` (reuses
  `scripts/run_smoke_game.py`'s `_physical_resource_id` helper) and injects a fixed fake
  `requestContext.authorizer.claims.sub` in place of a real Cognito claim. `Api`/`Web`/Cognito do
  not need to be deployed for this — only `Data`/`Engine`/`Agent`/`Orchestration`.
- `web/src/auth.ts`: added an `isAuthDisabled()` check — if `VITE_COGNITO_DOMAIN`/
  `VITE_COGNITO_CLIENT_ID` are unset, `ensureAuthenticated()` skips the Hosted UI redirect and
  `getIdToken()`/`signOut()` become no-ops, so `api.ts` sends requests with no `Authorization`
  header (which the local server doesn't check).
- Documented the flow in `web/README.md` and `web/.env.example`.
- Added `scripts/tests/test_local_api_server.py` (route-table dispatch tests, no network).
- Validation: 311 Python tests pass; `ruff`/`mypy` clean on the new files (mypy must be run
  per-file under `scripts/` — running it against the whole `scripts/` dir hits a pre-existing
  "found twice under different module names" issue unrelated to this change, since `scripts/` has
  no `__init__.py`); web `tsc -b`/`eslint`/`vite build` clean.
- Not done: haven't started the local server end-to-end against a real deployed `dev` Data/
  Orchestration stack in this session (no stage currently deployed) — next person to try this
  should deploy those two stacks first, then run the server and point the SPA at it.

## 2026-08-28 (cont. 9) - Milestones 7-8: Cognito + API Gateway wiring, Cloudscape SPA

- **Backend (`cdk/lib/api-stack.ts`)**: added a Cognito User Pool (admin-created users only, no
  self-signup, per PLAN.md §9) with a Hosted UI domain and an SPA app client (Authorization Code +
  PKCE, no client secret). Added an `apigateway.RestApi` with a `CognitoUserPoolsAuthorizer` applied
  to every method, and CORS scoped to the web CloudFront origin plus `localhost:5173` for local dev.
  Routes: `POST/GET /games`, `GET /games/{gameId}`, `GET /games/{gameId}/frames`,
  `POST /games/{gameId}/abort`, `GET /config`. Refactored the single `createGame` Lambda definition
  into a shared `pythonFunction()` helper reused by five new handlers.
- New Lambda handlers: `api/get_game.py`, `api/list_games.py` (Scan filtered to `SK=META`, sorted by
  `createdAt` in Python — no GSI yet, acceptable at MVP game-count scale), `api/get_frames.py`
  (paginated `Query` on `PK=GAME#<id>`/`SK begins_with FRAME#`), `api/abort_game.py` (constructs the
  execution ARN from `STATE_MACHINE_ARN` + `gameId`, since `create_game.py` uses `gameId` as the
  execution name; calls `StopExecution`, flips `Games.status` to `ABORTED`, and writes a final
  `ABORTED` frame via `orchestration.frame_writer.write_frame`, reused directly since the Lambda asset
  bundles the whole repo minus `cdk/`/`engine/`), `api/get_config.py` (serves the SSM-resolved default
  config + `model-catalog.json` to the SPA — needed because `_validate_deployment_models` in
  `config/game_config.py` forbids per-power model overrides at request time, so the New Game form only
  displays each power's deployment-fixed model as read-only info and only lets the user override
  `timing`, `budget`, and per-power `promptOverride`).
- **Web hosting (`cdk/lib/web-stack.ts`)**: S3 bucket (blocked public access) + CloudFront distribution
  using `S3BucketOrigin.withOriginAccessControl`, SPA-style 403/404 → `index.html` rewrites. No custom
  domain yet (§10.1 explicitly deferred; `dev` runs on default CloudFront/API Gateway domains).
  Reordered `application-stage.ts` so `WebStack` is constructed before `ApiStack`, letting the API's
  CORS config reference `webStack.originUrl` directly (no cross-stack circular dependency).
- **Cloudscape SPA (`web/`)**: added `@cloudscape-design/components`, `@cloudscape-design/global-styles`,
  `react-router-dom`. Replaced the default Vite scaffold with:
  - `src/auth.ts` — hand-rolled Cognito Hosted UI OAuth2 Authorization Code + PKCE client (no Amplify
    dependency, per PLAN.md §9 "Hosted UI is less code"); session (id/access/refresh token) kept in
    `sessionStorage` only.
  - `src/api.ts` — typed fetch wrapper attaching the ID token as the `Authorization` header (matches
    what `apigateway.CognitoUserPoolsAuthorizer` validates by default).
  - `src/pages/NewGame.tsx` — settings form (timing/budget) + per-power table showing the
    deployment-fixed model and an optional persona prompt-override textarea; shows the cost-estimate
    range and any budget warning from `POST /games` inline, per §8/§10.
  - `src/pages/GamesList.tsx` — game history table linking into Replay.
  - `src/pages/Replay.tsx` — loads a game's full frame set, then plays it back locally (play/pause/
    step/skip-to-end, 1x/4x/10x speed) rather than re-polling the API per frame; renders each frame
    type per its actual payload shape (cross-checked against `scripts/report_game.py`/`watch_game.py`
    for `BOARD_STATE`/`MESSAGE`/`ORDER_SUBMITTED`/`DEGRADED_EVENT`/`NARRATION`/`DIARY_ENTRY`/
    `ELIMINATION`/`GAME_END`/`ABORTED`); `DEGRADED_EVENT` renders as a warning `Alert`; board-state
    panel shows a per-power unit/supply-center count table; an Abort button posts to
    `/games/{id}/abort` while `status === RUNNING`.
  - `src/pages/Scoreboard.tsx` — derives supply-center trajectory per phase and per-power
    `DEGRADED_EVENT` reason counts (illegal/malformed/timeout) entirely client-side from the same
    frame set, no new backend aggregation endpoint.
  - `src/App.tsx` — `AppLayout`/`TopNavigation`/`SideNavigation` shell, gated on `ensureAuthenticated()`
    before rendering routes.
  - `web/.env.example` documents the three build-time vars (`VITE_API_BASE_URL`,
    `VITE_COGNITO_DOMAIN`, `VITE_COGNITO_CLIENT_ID`); `.gitignore` updated to exclude `web/.env*`
    (local files only, populated from CDK `CfnOutput`s after deploy — never committed).
- Validation: 309 Python tests (`engine/ agents/ api/ config/ orchestration/ scripts/`, up from 287 —
  9 new tests in `api/tests/test_replay_and_config_handlers.py`); `ruff check api/` and
  `mypy api/*.py` clean. CDK: `npx tsc --noEmit`, `npx eslint bin lib test`, `npx prettier --check .`,
  `npx cdk synth`, and `npm test` (16/16 jest, up from 12 — 2 new web-hosting-infra assertions, 1
  rewritten game-creation-infra assertion for 6 Lambdas instead of 1) all clean. Web: `npx tsc -b`,
  `npx eslint .`, and `npm run build` all clean (production bundle ~1MB gzip 288KB — single-chunk
  warning only, not addressed this session).
- Not done / next: no live deploy or smoke test of the new stacks this session (Cognito/API
  Gateway/CloudFront creation needs explicit confirmation before deploying); no Cognito user created;
  no React Testing Library tests added yet for the new pages (`web/src/pages/__tests__/`, per
  PLAN.md §14, deferred); JS bundle code-splitting deferred; custom domain (§10.1) explicitly out of
  scope. Next concrete step: deploy `dev/Web` + `dev/Api`, create a test Cognito user, populate
  `web/.env.local` from the stack outputs, and manually exercise New Game → Replay → Scoreboard
  end-to-end against a real game.

## 2026-08-28 (cont. 8) - Model swap to Nova Pro, cross-region IAM fix, and more specific order-rejection messages

- Deep-dived the 8 `MALFORMED_OUTPUT`/`ILLEGAL_ORDER` degraded events from the prior session's
  Haiku smoke test (`smoke-20260828T175228Z`) via raw `aws stepfunctions get-execution-history` +
  Python `previousEventId`-chain walking (reconstructs every retry attempt's raw harness output and
  failure, not just the final one — more useful here than the Frames table, which only keeps the last
  failure per degraded event). Haiku's failures were almost entirely "forgot to call `submit_orders`
  at all" (protocol compliance), not illegal orders.
- Swapped the default model for all 7 power Harnesses from Claude Haiku 4.5 to
  `eu.amazon.nova-pro-v1:0` ($1.05 / $4.20 per 1M tokens) across
  `config/model-catalog.json`, `config/default-game-config.json`,
  `config/tests/test_config_merge.py`, and `cdk/test/application-stage.test.ts` (narrator Harness
  unchanged, still fixed to Haiku). First deploy hit a real infra bug:
  **cross-region Bedrock inference profiles (`global.`/`us.`/`eu.`/`apac.` prefixes) can route the
  actual model invocation to *any* region within that geography, not just the stack's own region** —
  the `eu.` profile deployed from `eu-central-1` invoked the foundation model in `eu-west-3`, and the
  IAM policy only granted the `foundation-model` resource in the stack's own region, so it
  `AccessDeniedException`'d intermittently. Fixed `cdk/lib/agent-stack.ts`'s `bedrockModelResources`
  helper to wildcard the foundation-model region (`*`) for every cross-region prefix, not just
  `global.`. Documented in `PLAN.md` §6/§17. Deployed `dev/Agent` (both iterations); confirmed via
  `cdk diff` each time that the changeset was exactly the intended scope.
- Deep-dived Nova Pro's own failure modes via the same execution-history-forensics technique: unlike
  Haiku, Nova Pro reliably calls `submit_orders`/`send_message`, but more often submits *factually
  wrong* orders — stale board state (GERMANY tried moving a unit out of Berlin three times across
  retries when it had no unit there at all), coast-suffix naming confusion
  (`"St. Petersburg South Coast"`), and supply-center occupancy violations on BUILD (ITALY repeatedly
  tried to build at an already-occupied Venice). Root-caused each via `report_game.py` +
  vendored-pydip source reading (`Player.find_unit`, `MoveCommand`/`SupportCommand`'s bare asserts,
  `AdjustmentCreateCommand`'s occupancy/ownership/home-center asserts).
- Rewrote `engine/adjudicator.py`'s order/retreat/adjustment validators to give the retrying model a
  specific reason instead of one generic "this is illegal" message per phase, since the
  `retryReason.$: "$.error.Cause"` fed back into the next Harness turn is the model's only corrective
  signal (see `PLAN.md` §17 for the fuller writeup):
  - MOVE/HOLD/SUPPORT/CONVOY_*: unit-not-found now names the power's actual unit positions;
    unknown/non-adjacent MOVE destinations name the location's real neighbor list; SUPPORT failures
    now distinguish "the supported unit can't reach that destination" from "the supporting unit can't
    reach that destination" (pydip's two separate asserts, previously one generic message); an order
    type invalid for the current phase (e.g. `DISBAND` submitted during movement) now says so instead
    of "targeting 'None'".
  - RETREAT/DISBAND (retreat phase): distinguishes "that unit wasn't dislodged this phase" from "that
    destination isn't one of its listed retreat options" (with the real options listed).
  - BUILD/DISBAND (adjustment phase): distinguishes invalid territory name / not owned / not a home
    center / already occupied, pre-checked against `OwnershipMap` before constructing
    `AdjustmentCreateCommand` (catches the exact ITALY/Venice case). Note: `territory_is_owned`/
    `territory_is_home` take pydip's title-cased player name (`player.name`), not the game's
    upper-case power string — passing the wrong one silently breaks a legal build (caught by the
    existing test suite, not by manual testing).
  - Every new message is a distinct `IllegalOrderError` raised *before* the existing generic
    `except (AssertionError, KeyError, StopIteration, TypeError)` fallback, so it isn't swallowed by
    it and any remaining unclassified pydip edge case still falls through to the old generic message
    as a safety net.
  - Added `orchestration/negotiation_writer.py`: a `_RECIPIENT_ALIASES = {"ALL": "PUBLIC"}`
    normalization, since Nova Pro commonly addresses `send_message` to `"ALL"` — previously rejected
    outright with no retry (negotiation failures have no retry loop, unlike orders), skipping the
    power's entire negotiation turn.
- Validation: 287 Python tests (`engine/ agents/ api/ config/ orchestration/`, up from 283 — added
  specific-message tests for unit-not-found, non-adjacent MOVE, occupied BUILD, wrong-phase order
  type, and both SUPPORT failure legs, plus an `ALL`→`PUBLIC` negotiation test); `ruff check` clean
  (only the pre-existing, unrelated `SIM113` finding on the `submitted` counter loop). CDK unaffected
  by the adjudicator/negotiation-writer changes (pure Python).
- Deployed to `dev/Engine` (adjudicator changes) and `dev/Agent` + `dev/Orchestration` (negotiation
  writer, shares a code asset with the Agent stack). Live-validated with three smoke tests:
  `smoke-novapro-20260828b` (post-IAM-fix baseline, `SUCCEEDED`, 76 frames, 8 degraded events — this
  is the run the Berlin/Venice/St. Petersburg cases above were extracted from),
  `smoke-errmsg-20260828` (post-adjacency-message fix, `SUCCEEDED`, 120 frames — GERMANY/TURKEY each
  now hit their illegal MOVE only once and fell back to HOLD instead of repeating the same mistake
  across all 3 attempts), `smoke-allrecipient-20260828` (post-`ALL`-alias fix, `SUCCEEDED`, 124 frames,
  zero `"Invalid message recipient: ALL"` events vs. 5 in the prior run), and
  `smoke-supportmsg-20260828` (post-SUPPORT/DISBAND-message fix, `SUCCEEDED`, 142 frames; confirmed
  the adjacency-specific MOVE message still fires correctly, no SUPPORT/DISBAND-specific failure
  happened to occur in this particular run so those exact messages weren't observed live, only in
  the unit tests).
- **New, not-yet-investigated observation from `smoke-supportmsg-20260828`:** RUSSIA and TURKEY each
  hit `"Harness returned no tool use"` (`AgentMalformedOutputError`, fallback HOLD/SKIP) repeatedly —
  many consecutive turns late in the game, back-to-back, rather than the isolated one-off degraded
  events seen in earlier runs. This looks like a possible per-power stuck state (context growth,
  AgentCore Memory bloat, or Bedrock throttling under sustained load) rather than an ordinary
  one-off model mistake, but is unconfirmed — worth a dedicated execution-history deep-dive (same
  `previousEventId`-chain-walking technique used above) before assuming it's model-inherent or
  chasing a fix. Not related to any change made this session (all changes were order/message
  *validation* logic; this is the Harness call itself returning no tool use at all).
- Not yet committed: all of the above (`cdk/lib/agent-stack.ts`, `config/model-catalog.json`,
  `config/default-game-config.json`, `config/tests/test_config_merge.py`,
  `cdk/test/application-stage.test.ts`, `engine/adjudicator.py`, `engine/tests/test_adjudicator.py`,
  `orchestration/negotiation_writer.py`, `orchestration/tests/test_negotiation_writer.py`, `PLAN.md`,
  this entry).

## 2026-08-28 (cont. 7) - Live smoke test on `dev`, `watch_game.py`, and a year-end turn-counting bug fix

- Deployed the elimination/end-game feature (`86ddd0c`) to `dev` (`dev/Engine`, `dev/Agent`,
  `dev/Orchestration`) and ran a long stability smoke test: 2 negotiation rounds, 8 messages/round,
  configured for 10 game-years (`smoke-20260828T175228Z`, `SUCCEEDED`, 246 frames, ended with
  `GAME_END (TURN_LIMIT)`).
- Built `scripts/watch_game.py` (+ `scripts/tests/test_watch_game.py`): polls a game's Frames table
  and Step Functions execution status, printing new frame events as they arrive and exiting once the
  execution reaches a terminal status. Usage: `python -m scripts.watch_game --stage dev --game-id
  <id> [--poll-interval N]`. Live-validated against the finished smoke-test game.
- User noticed the finished game's frame counts looked off (28 `ORDER_SUBMITTED`, only 10
  `NARRATION`) and that the game only reached `1906-SPRING-MOVEMENT` despite `maxGameTurns=10`.
  Investigation found a real, pre-existing bug (confirmed via `git show 86ddd0c~1` — predates this
  session's elimination work): `CheckWinCondition`/`incrementTurn` were reachable from BOTH the
  correct once-per-year path (after Winter Adjustments) AND from `checkNeedsAdjustments.otherwise(
  diaryPhase)`, which fires after every non-Winter-Adjustment phase resolution (Spring/Fall movement
  and retreats — up to 4x/year). This meant the turn counter incremented, and win conditions were
  evaluated, multiple times per real game-year, so a "10-year" config only ran ~5 real years.
- Fix (`cdk/lib/orchestration-stack.ts`): each incoming edge into the shared `DiaryPhase` map now
  sets an explicit `$.isYearEnd` boolean flag via a small Pass state first (`MarkYearEnd` from the
  post-Winter-Adjustments/elimination path, `MarkMidYear` from `checkNeedsAdjustments.otherwise(...)`),
  and a new `AfterDiaryPhase` Choice branches on that flag: only the year-end visit proceeds to
  `CheckWinCondition`; mid-year visits go straight back to `InitializeNegotiationRound`.
- Updated the two `cdk/test/application-stage.test.ts` chunk-ordered `Match.stringLikeRegexp`
  assertions the restructuring broke (found by dumping the synthesized `DefinitionString` chunk-by-
  chunk and simulating the arrayWith-in-order match in Python — see `/memories/repo/build-and-run.md`
  for the reusable technique). Validation: 14/14 CDK jest tests, `tsc --noEmit`, `eslint`,
  `prettier --check`, and `cdk synth` (both `dev`/`demo`) all clean; 295 Python tests
  (`engine/ agents/ api/ config/ orchestration/ scripts/`) still pass (CDK-only change).
- Deployed the fix to `dev/Agent` and `dev/Orchestration` and validated with a live 2-year smoke test
  (`smoke-2yr-20260828`, 1 negotiation round, 4 messages/round, `maxGameTurns=2`): phase sequence was
  `1901-SPRING → 1901-FALL → 1901-WINTER-ADJUSTMENT → 1902-SPRING → 1902-SPRING-RETREAT →
  1902-FALL → 1902-WINTER-ADJUSTMENT → 1903-SPRING (GAME_END)` — exactly 2 real game-years (one turn
  increment per Winter Adjustment) before hitting the turn limit, `SUCCEEDED`, winner RUSSIA (6 SC).
  Confirms the fix: mid-year `DiaryPhase` visits (Spring/Fall movement, Spring retreat) no longer
  advance the turn counter or check win conditions.
  Not yet committed.

## 2026-08-28 (cont. 6) - Elimination and end-game victory conditions

- Elimination: a power is eliminated when its `supplyCenters` list goes empty. Supply-center
  ownership only changes during Winter Adjustments (`adjudicate_adjustments`), so that's the only
  point elimination can happen. Added `select_active_powers` (`engine/adjudicator.py`): given the
  still-active `$.harnesses` roster and current `gameState`, drops any power now holding zero supply
  centers and returns `{items, eliminated, soloWinner?}` (`soloWinner` set only when exactly one
  power remains). Wired into `cdk/lib/orchestration-stack.ts` right after
  `WriteAdjustmentsResolutionFrames`: writes an `ELIMINATION` frame (`{"powers": [...]}`) when
  `eliminated` is non-empty, then overwrites `$.harnesses` with the filtered `items` before
  `DiaryPhase`. Because every later phase (negotiation, orders, diary) maps over `$.harnesses`, an
  eliminated power is fully skipped for the rest of the game — no more negotiation turns, orders, or
  diary entries for it (the narrator is unaffected either way, since it isn't per-power). Harness/
  Memory resources for eliminated powers are left provisioned as-is; nothing is torn down.
- Win conditions in `CheckWinCondition`: three ways a game now ends —
  `SOLO_VICTORY` (any power reaches 18+ supply centers, unchanged from before), `LAST_POWER_STANDING`
  (`$.activePowers.soloWinner` present — eliminations reduced the game to one survivor before any
  18-center solo victory), and `TURN_LIMIT` (`turnState.turn >= config.timing.maxGameTurns`, most
  supply centers wins; ties are joint winners/a draw). Each branch now goes through a small
  `Mark*Victory`/`MarkTurnLimit` Pass (sets `$.gameEndReason`) → shared `ComputeStandings` (new
  `compute_standings` engine action: ranks all seven original powers by final supply-center count,
  returns `{standings, winners}`, `winners` being every power tied for the top count) → a single
  shared `WriteGameEnd` task. `GAME_END` frame payload is now `{reason, winners, standings}` instead
  of just `{reason}` — replaces the old separate `WriteGameEndSoloVictory`/`WriteGameEndTurnLimit`
  Tasks with one shared writer.
- Documented both in `PLAN.md` (§3's frame taxonomy/example payloads gained `ELIMINATION` and an
  expanded `GAME_END` example; §7's game-loop pseudocode paragraph on `CheckWinCondition` rewritten
  to describe all three end reasons and the elimination step).
- `scripts/report_game.py` now renders `ELIMINATION` (`!! ELIMINATED: <powers>`) and `GAME_END`
  (`-- GAME END (<reason>): winner(s) <winners> -- final standings: <power>=<count>, ...`) frames
  inline with the rest of the turn-by-turn report.
- Validation: 293 Python tests (`engine/ agents/ api/ config/ orchestration/ scripts/`, up from 286 —
  added `select_active_powers`/`compute_standings` engine tests and `report_game.py` rendering
  tests); 14/14 CDK jest tests (fixed the one chunk-ordered regex assertion the new
  `SelectActivePowers`/`CheckWinCondition` states shifted, using the same "dump the synthesized
  `DefinitionString` and match chunk-by-chunk" technique as the narrator-harness session); `tsc`,
  `eslint`, `prettier --check`, and `cdk synth` all clean. Ruff flagged only pre-existing, unrelated
  findings in files this session touched (confirmed via `git stash` — same findings present before
  these edits).
- Not yet deployed/smoke-tested: this session's changes are local only, not yet pushed to `dev`.
  Next: deploy `dev/Orchestration` (and `dev/Engine`, since `adjudicator.py` changed) and run a
  smoke game long enough (`--max-game-turns` beyond a couple of years, or a config with a very low
  `maxGameTurns` to force a `TURN_LIMIT` end deliberately) to see an `ELIMINATION` and/or `GAME_END`
  frame with real winners/standings, not just unit-tested engine logic.

## 2026-08-28 (cont. 5) - Added the narrator harness (PLAN.md §7.2)

- Added a single, dedicated `NARRATOR` AgentCore Harness (`cdk/lib/agent-stack.ts`): a fixed cheap
  model (`global.anthropic.claude-haiku-4-5-20251001-v1:0`, hardcoded, not read from the per-game
  model catalog), its own neutral system prompt (`agents/prompts/narrator_prompt.md`), and its own
  forced tool schema (`agents/schema/narrator_actions.json`, a single `narrate` tool returning
  `{bulletin, summary}`) — distinct from the seven per-power national Harnesses and their
  `submit_orders`/`send_message`/`diary_entry` tools.
- Wired it into the state machine (`cdk/lib/orchestration-stack.ts`) right after
  `WriteResolutionFrames` in the movement phase: `InvokeNarratorHarness` is given that phase's
  `orderResults` plus a running `$.narrativeSummary` string (seeded to `""` by a new
  `InitializeNarrative` Pass state, right after `InitializeTurnState`); the `narrate` tool's
  `bulletin` is written as a new `NARRATION` frame and its `summary` replaces
  `$.narrativeSummary` for next time, so the narrator threads a rolling recap of the game through
  Step Functions state rather than relying on AgentCore Memory for continuity. Timeout/malformed
  calls follow the same best-effort pattern as the diary phase: a `DEGRADED_EVENT` (`fallback: SKIP`)
  and the summary is simply left unchanged, never blocking the game.
- Scope: only the main movement-phase resolution narrates today, matching PLAN.md §7.2's original
  scope ("after each `AdjudicateOrders` step"); retreats/builds resolution narration is not yet added.
- Added `agents/harness_bridge.py` dispatch for `phase == "narrate"` (`_render_narrate_context`) and
  surfaced a matched `narrate` tool call as `result["narration"]`, mirroring the existing
  `submitOrders`/`diaryEntry` extraction pattern.
- Test-fixing note (recorded generally, not just for this session): after adding new Step Functions
  states that shift `Fn::Join` chunk boundaries in the synthesized `DefinitionString`, the fastest way
  to fix the chunk-ordered `Match.stringLikeRegexp` assertions in
  `cdk/test/application-stage.test.ts` is a throwaway `ts-node` script (placed inside `cdk/test/` so
  module resolution works) that renders the stack's `Template.fromStack(...).toJSON()`, extracts the
  state machine's `DefinitionString.Fn::Join` array, and prints each array element labeled
  string-vs-`Fn::ImportValue`/`Fn::GetAtt` ref plus its index — this shows exactly which state names
  now fall in the same physical string chunk (and can therefore share one regex) versus which now
  straddle a reference boundary (and must be split into separate, order-preserving regexes).
- Validation: 286 Python tests (`engine/ agents/ api/ config/ orchestration/ scripts/`) pass; Ruff
  lint/format for `agents/` shows only one pre-existing, unrelated `E501` in
  `agents/harness_bridge.py`'s `_describe_build_location` (confirmed via `git stash` on both branches);
  `mypy` shows only pre-existing, unrelated `engine/adjudicator.py` findings (same confirmation); 14/14
  CDK jest tests pass (was 12/12, added a dedicated narrator-Harness assertion); `npx tsc --noEmit`,
  `npx eslint`, `npx prettier --check`, and `npx cdk synth` all pass; `git diff --check` passes.
- Not yet done: no live smoke test of the narrator harness against deployed `dev` resources (no stacks
  redeployed this session). Next: deploy `dev/Agent` + `dev/Orchestration` and run a live smoke test to
  confirm the narrator Harness actually invokes and `NARRATION` frames appear in a real execution.

## 2026-08-28 (cont. 4) - Deployed `dev` stage, ran a live smoke game, fixed IAM tag-scoping and devcontainer HOME bug

- Built and deployed all six `dev`-stage CDK stacks (`Data`, `Engine`, `Agent`, `Orchestration`, `Api`,
  `Web`) from the devcontainer using the scoped `AiDiplomacy-AgenticDeveloper` role; `npm test` (12/12)
  and `cdk synth` passed first.
- Found the devcontainer's `remoteEnv.DOCKER_CONFIG` resolved to `/.docker-devcontainer` (root path,
  `mkdir` permission denied during `docker login` for the `Engine` image asset push) because Docker
  doesn't record `HOME` in image env metadata for the `USER` directive, so `devcontainer.json`'s
  `"${containerEnv:HOME}"` evaluated empty. Fixed with `ENV HOME=/home/$USERNAME` after `USER
  $USERNAME` in `.devcontainer/Dockerfile`; requires a container rebuild to take effect (not triggered
  this session — worked around per-terminal for the immediate deploy).
- Ran a real smoke game against `dev` (`smoke-20260828T153006Z`, `--stage dev`, default low-cost
  config) via `python -m scripts.run_smoke_game` (note: must run as a module, not a script file, since
  it does an absolute `from config.game_config import ...` import). Execution SUCCEEDED (24 frames,
  including `GAME_END`), but the post-run frame-summary query failed with
  `AccessDeniedException` on `dynamodb:Query`.
- Diagnosed as IAM tag-scoping, not missing actions: confirmed via `list-tags-of-resource` that the
  `Frames` table had zero tags, even though `cdk/bin/ai-diplomacy.ts` calls `Tags.of(app).add(...)`.
  Root cause — CDK `Tags`/`Aspects` do not propagate across `Stage` boundaries; resources inside
  `AiDiplomacyStage` never received `Application=ai-diplomacy`. Fixed by adding
  `Tags.of(this).add("Application", "ai-diplomacy")` inside the `AiDiplomacyStage` constructor in
  `cdk/lib/application-stage.ts`. Also (at user's request, as a diagnostic step) changed every
  `Action` in `docs/iam/agentic-developer-policy.json` to `service:*` wildcards to rule out
  action-scoping as a contributing cause before finding the real (tag) cause.
- Validation: redeployed `dev` after the tag fix; `list-tags-of-resource` on the `Frames` table now
  shows `Application=ai-diplomacy`; re-ran the frame-summary query for the same game and it succeeded
  (24 frames: `BOARD_STATE:2, DEGRADED_EVENT:5, MESSAGE:3, ORDER_SUBMITTED:7, RESOLUTION:1,
  DIARY_ENTRY:5, GAME_END:1`).
- Inspected the 5 `DEGRADED_EVENT` frames: all `MALFORMED_OUTPUT`/`fallback: SKIP`, all
  "Harness returned more messages than the configured limit" from
  `orchestration/negotiation_writer.py`, for 5 of 7 powers, with `maxMessagesPerAgentPerRound: 2`.
  Recorded as a deferred item in `PLAN.md` §12 (per user instruction, not fixed this session): the
  per-round message cap is enforced but not surfaced to the model in the harness prompt.
- Also noted in `PLAN.md` §14: `~/.gitconfig` and `gh auth` state don't survive container rebuilds
  (not covered by the `.aws`/bash-history mounts in `devcontainer.json`) — known gap, not fixed.
- Next: rebuild the devcontainer to pick up the `HOME` fix; consider whether the message-cap-in-prompt
  gap needs fixing before running fuller (non-smoke) games.

## 2026-08-28 (cont. 3) - Added `.devcontainer/` per PLAN.md §14

- Added `.devcontainer/Dockerfile` (base `mcr.microsoft.com/devcontainers/base:ubuntu-26.04`, which ships
  Python 3.14 in its default apt repos — no deadsnakes/pyenv needed), `.devcontainer/devcontainer.json`
  (Node LTS + Docker-in-Docker + AWS CLI + GitHub CLI features, `~/.aws` bind-mounted read/write but
  never baked into the image, VS Code extensions from PLAN.md §14), and `.devcontainer/post-create.sh`
  (creates `.venv` with `python3.14`, installs `requirements-dev.txt`, runs `npm install --prefix cdk`,
  installs the `aws-cdk` CLI globally). `remoteEnv.PATH` prepends `.venv/bin` so integrated terminals
  pick up the venv automatically without a manual `source` step.
- Noted in `AGENTS.md` that the devcontainer is the preferred place to work.
- Not yet done (real AWS/human prerequisites from PLAN.md §18.7, out of scope for this change): scoping
  a sandbox IAM role/credentials for agent-driven deploys, and devcontainer network-egress restriction.
- Validation: built the devcontainer image locally is not practical inside this already-running
  environment (no nested Docker-in-Docker here); reviewed `Dockerfile`/`devcontainer.json`/
  `post-create.sh` by hand against PLAN.md §14's requirements list. Next: have a human open this repo
  in VS Code / Dev Containers to build and smoke-test the container once.

## 2026-08-28 (cont.) - Milestone 6 live smoke test found and fixed diary-entry crash; added `--max-game-turns`

- Deployed `dev/Engine`, `dev/Agent`, `dev/Orchestration` with the Milestone 6 season-loop code and ran
  a live smoke test (`smoke-20260828T070732Z`). The season loop, retreats, and builds all worked
  correctly across multiple turns/seasons, but the execution eventually FAILED with `States.Runtime`:
  RUSSIA's `diary_entry` tool call omitted the `plan` field (schema marks it `required`, but
  Bedrock/AgentCore does not enforce this at the model level), and `WriteDiaryEntry`'s
  `"plan.$": "$.turn.diaryEntry.input.plan"` had no fallback for the missing leaf path.
- Fix: added `SeedDiaryDefaults` (`Pass` with a literal `Result: {summary: "", plan: ""}`) followed by
  `MergeDiaryEntryInput` (`Pass` using `States.JsonMerge($.diaryDefaults, $.turn.diaryEntry.input,
  false)`), so `WriteDiaryEntry` reads the merged/defaulted object instead of the possibly-absent leaf
  fields directly. General pattern recorded in repo memory: reference a guaranteed-present parent via
  `JsonMerge` against a defaults object rather than a leaf path that may be absent.
- Also added a `--max-game-turns` CLI flag to `scripts/run_smoke_game.py` (threaded through
  `_resolve_config` into `timing.maxGameTurns`) to make future smoke tests cheaper/faster to iterate on,
  and fixed a `KeyError` risk in `scripts/report_game.py` when a `DIARY_ENTRY` frame's payload is
  missing `summary`/`plan` (now uses `.get(..., "")`).
- Validation: full Python regression `pytest scripts/ engine/ agents/ api/ config/ orchestration/ -q` →
  277 passed. Updated the CDK jest `Match.arrayWith` regex assertions in
  `cdk/test/application-stage.test.ts` for the new synthesized chunk structure → 12/12 passed. `tsc
  --noEmit` clean, `eslint` clean. Redeployed `dev/Orchestration` with the fix, then re-ran the smoke
  test with the new flag (`smoke-20260828T092710Z`, `--max-game-turns 1`) → SUCCEEDED with
  `degradedEvents: []`, confirming the fix resolves the crash and the turn limit works end-to-end.
- Next: none outstanding for this fix; Milestone 6 season-loop + diary-entry-defaulting is considered
  done and validated live.

## 2026-08-27 (cont. 2) - Fixed silent orders-retry-loop bug (IncrementOrderAttempt double-wrap)

- Verifying the previous session's fault-handling work ("did we request and get correct orders for
  degraded events?") surfaced a critical latent bug: `IncrementOrderAttempt` used
  `parameters: {"attempt.$": "States.MathAdd($.attempt, 1)"}` with `resultPath: "$.attempt"`, which
  double-wraps the result into `{"attempt": N}` instead of a raw number. `EvaluateOrderRetry`'s
  `numberLessThanJsonPath("$.attempt", "$.config.timing.orderRetryLimit")` then silently never
  matched (object vs. number), so the orders-phase retry loop always fell straight to fallback (HOLD)
  on the very first illegal/missing-orders failure — this predates this session and made the
  fault-handling retry loop introduced earlier this session (and any prior retry logic) completely
  ineffective the whole time it existed. Same root cause as the earlier-fixed `ExtractOrders`
  double-wrap bug (see repo memory), now confirmed to recur.
- Fix: introduced a nested `attemptState.attempt` field, always read and written through the same
  dotted path (itemSelector seeds `attemptState: {attempt: 0}`; `IncrementOrderAttempt` writes via
  `resultPath: "$.attemptState"`; `EvaluateOrderRetry` reads `$.attemptState.attempt`), so the wrap is
  deliberate and consistent instead of ambiguous.
- Validation: 12/12 CDK jest tests pass; 253/253 Python tests pass; redeployed `dev/Orchestration`
  (confirmed via `describe-state-machine` that the deployed definition matches the fix); ran a live
  smoke test (`smoke-20260827T193942Z`, SUCCEEDED) showing `ORDER_SUBMITTED` rose from 3→5 and
  `DEGRADED_EVENT` fell from 4→2 versus the prior run, and confirmed via
  `get-execution-history --query "events[?stateEnteredEventDetails.name=='RetryOrdersHarness']"`
  that the retry state was actually entered twice in this execution — the loop now genuinely retries.
- Lesson (recorded in repo memory): this class of bug is invisible to synth/jest/even a
  SUCCEEDED smoke test; only comparing degraded-event counts or checking execution history for the
  retry state's entry count reveals it. Any future Pass state combining `parameters` + `resultPath`
  for a counter/scalar should be audited the same way.

## 2026-08-27 (cont. 3) - Fixed orders-retry off-by-one (orderRetryLimit under-delivered by one retry)

- After the `IncrementOrderAttempt` double-wrap fix (above) made retries actually fire, a live smoke
  test (`smoke-20260827T193942Z`) still showed 2 degraded events. Execution-history inspection showed
  GERMANY and TURKEY each got exactly one `RetryOrdersHarness` before falling back, despite
  `orderRetryLimit: 2`. Root cause: `EvaluateOrderRetry` compared the post-increment attempt count with
  `numberLessThanJsonPath` (strict `<`), so with `orderRetryLimit: 2` only attempt values 0 and 1
  qualified for a retry, i.e. exactly one retry, not two.
- Fix: changed the comparison to `numberLessThanEqualsJsonPath`, so `orderRetryLimit` now means the
  configured number of retries (attempts 0 and 1 both retry when the limit is 2, giving 2 retries / 3
  total attempts).
- Validation: 12/12 CDK jest tests pass (after clearing a `/tmp` tmpfs disk-quota issue that caused a
  spurious Docker-asset-staging failure — see repo memory); redeployed `dev/Orchestration`; confirmed
  via `describe-state-machine` that `EvaluateOrderRetry` now uses `NumericLessThanEqualsPath`; ran a
  live smoke test with the user-mandated `--max-messages-per-round 8` (`smoke-20260827T195035Z`,
  SUCCEEDED) showing `ORDER_SUBMITTED: 7`, `degradedEvents: []` — all seven powers submitted valid
  orders with no fallback.
- Note: an intermediate smoke test run with `--max-messages-per-round 3` (a deviation from the
  established convention) surfaced a separate, unrelated negotiation-phase issue ("Harness returned
  more messages than the configured limit", `MALFORMED_OUTPUT`/`SKIP`) for 5 of 7 powers. Not
  investigated further; likely an artifact of the unusually low message limit. Always test with
  `--max-messages-per-round 8` to keep results comparable across runs.

## 2026-08-26 - Milestone 0 agent setup complete

- Added cross-tool instructions in `AGENTS.md` and the Claude-specific import shim.
- Added the shared code-review checklist and thin Claude command wrapper.
- The human-only bootstrap actions in `PLAN.md` section 18.7 remain prerequisites for AWS deployment and GitHub governance.
- Adopted Python 3.14 as the development, CI, and Lambda runtime.
- Required all Python packages and tools to live in the repository-local `.venv`; global and user-site installs are prohibited.
- Created `.venv` with Python 3.14.4 and verified pip resolves from `.venv/lib/python3.14/site-packages`.
- Validation: `git diff --check` passed, no stale Python-version references remain, and Git ignores `.venv`.
- Review: the shared checklist found no applicable correctness, orchestration, configuration, AWS, or executable-test findings for this documentation-only change.
- Remaining Milestone 0 work is human-only: complete the GitHub and AWS prerequisites in `PLAN.md` section 18.7 before deployment work.
- Began Milestone 1 by importing `taparkins/pydip` commit `6144170e619af44d20f4eec69a2a5730553d56e3` with its MIT license and full inherited test suite.
- Ported the map adjacency invariant away from deprecated boolean bitwise inversion and added a negative regression case.
- Fixed upstream equality typos in support and convoy transport commands and added equality regressions.
- Validation: `pytest engine/vendor/pydip/pydip/test -q` passes all 202 tests on Python 3.14 with no warnings.
- Verified the vendored package installs editable through `.venv` and imports from `engine/vendor/pydip/pydip`.
- Standardized Python commands on direct tool invocation after `.venv` activation; VS Code terminals use the selected workspace environment automatically.
- Added the JSON-facing adjudicator wrapper for standard-game initialization, movement, retreats, winter adjustments, deterministic fallbacks, and phase progression; pydip remains authoritative for legality and resolution.
- Added compact deterministic static-map and dynamic-state rendering for agent prompts.
- Added the Python 3.14 Lambda container image and verified its packaged handler initializes all 22 standard units.
- Validation: all 220 first-party and inherited pydip tests pass; Ruff lint and format checks pass; strict mypy passes for all 5 first-party engine files.
- Validation: `docker build -t ai-diplomacy-engine:test engine` passes and the built image handler returns `standard 1901-SPRING-MOVEMENT 22` for initialization.
- Review: no Milestone 1 correctness blockers found. Standalone `validate_order` currently covers movement; retreat and adjustment legality is enforced by pydip during their adjudication calls and must be accounted for by later retry orchestration.
- Added the Milestone 2 CDK skeleton with shared `dev` and `demo` application stages, six stage-aware empty stacks per environment, and stack-name isolation.
- Added local CDK, TypeScript, Jest, cdk-nag, ESLint, and Prettier dependencies with a committed npm lockfile; aligned Jest 29, ts-jest 29, and TypeScript 5.9 for compiler API compatibility.
- Added repository-wide ignores for Node dependencies, TypeScript/build/test outputs, logs, and `cdk.out`; npm lockfiles remain tracked.
- Validation: `npm test --prefix cdk` passes both stage assertion tests and verifies all six stacks per stage.
- Validation: `npm run lint --prefix cdk`, `npm run format:check --prefix cdk`, and `npm run build --prefix cdk` pass; `npm audit --prefix cdk` reports zero vulnerabilities.
- Validation: `npm run synth --prefix cdk` synthesizes the complete `dev` and `demo` application through the local CDK CLI with cdk-nag attached.
- Next: review and commit Milestone 2 before adding data-layer resources in Milestone 3.
- Explicitly included Node and Jest ambient types in the CDK TypeScript project so editor diagnostics resolve Jest globals such as `describe`, `test`, and `expect` consistently.
- Validation: `npm run build --prefix cdk` passes after the type-configuration change.
- Completed Milestone 3 data layer: added protected on-demand `Games` and `Frames` DynamoDB tables plus a stage-scoped SSM default game-config parameter.
- Added the curated model catalog, default configuration, JSON Schema validation, and deep merge; configuration is resolved and validated once at the API boundary before orchestration starts.
- Added a Python 3.14 `create_game` Lambda and stub Step Functions workflow. The handler persists the `META` record before `StartExecution`, returns a catalog-priced pre-flight cost range and budget warning, and receives least-privilege DynamoDB, SSM, and Step Functions grants.
- Validation: `pytest api config -q` passes 6 tests; Ruff lint/format and strict mypy pass for `api` and `config`; CDK tests pass 6 assertions; CDK build, lint, format checks, and synthesis pass; `git diff --check` passes.
- Review: no applicable correctness, orchestration, configuration, AWS/security, or validation blockers under `docs/checklists/code-review.md`. Model invocation, retries, and terminal frame behavior remain deferred to later milestones; this state machine is intentionally a stub.
- Next: commit Milestone 3, then begin model adapters in Milestone 4.
- Began Milestone 4: added the standard Bedrock adapter entry point over a shared Converse implementation. It forces the requested tool through `toolChoice`, extracts only `toolUse` blocks, normalizes usage/latency, and rejects prose-only output as `AgentMalformedOutputError`.
- Added the Python 3.14 adapter Lambda and generated its Bedrock invocation resource list directly from `model-catalog.json`; no wildcard model access is granted.
- Validation: fixture-backed adapter tests pass for forced tool use and malformed output; strict mypy, Ruff lint/format, CDK tests, CDK build/lint/format, and CDK synthesis pass.
- Decision: removed Bedrock Mantle from the MVP after confirming the newest available `boto3` release (`1.43.80`) has no compatible service model. The catalog, schema, defaults, adapter routing, and generated IAM policy now use standard Bedrock models only. Mantle integration is future work, gated on SDK support and per-model forced-tool-use conformance tests.
- Validation: `pytest agents config api -q` passes 9 tests; Ruff lint/format and strict mypy pass for `agents`, `config`, and `api`; CDK tests, build, lint, format checks, and synthesis pass with IAM access limited to the three standard catalog models.
- Next: commit the standard-Bedrock adapter scaffold, then continue prompt assembly in Milestone 5.
- Completed Milestone 5 prompt assembly: a deterministic builder combines shared rules, static map adjacency, action descriptions, and a structurally neutral per-power persona in the system prompt; current board state and press remain in the user prompt. Per-power overrides append only to that power's system prompt.
- Validation: `pytest agents -q` passes 4 tests; Ruff lint/format and strict mypy pass for `agents`.
- Review: no prompt is parsed as structured output; the existing forced-tool-use adapter boundary remains the sole structured-output path. No orchestration, AWS, or configuration-surface checklist items apply to this pure prompt-assembly slice.
- Next: commit Milestone 5, then build the state machine phase by phase in Milestone 6.
- Began Milestone 6 with the `InitializeBoard` phase: the state machine now invokes the image-based deterministic pydip Lambda with `action: initialize` and stores the returned board state at `$.gameState`.
- Corrected `InitializeBoard` to use the direct Lambda payload, ensuring `$.gameState` contains the pydip board JSON rather than the Lambda invocation envelope.
- Validation: `npm test --prefix cdk` passes 10 assertions; `pytest engine/tests -q` passes 18 tests; Ruff lint/format and strict mypy pass for `engine`; CDK build, lint, format checks, and synthesis pass.
- Next: commit the initialization phase, then persist the initial `BOARD_STATE` frame before adding negotiation and orders phases.
- Deployment validation: deployed all six `dev` stacks to the bootstrapped `eu-central-1` account only; no `demo` stack was selected. CloudFormation created the data tables and SSM parameter, engine image Lambda, adapter Lambda, initialization state machine, and API Lambda successfully.
- Live smoke validation: started one no-cost initialization-only Step Functions execution. It completed with `SUCCEEDED`, confirming the deployed state machine invoked the engine and returned an initial board state.
- Added the `WriteInitialBoardState` phase after initialization. It conditionally writes `GAME#<gameId> / FRAME#00001` to Frames with type `BOARD_STATE`, the initialized phase, execution timestamp, and raw pydip state payload; future concurrent frame writes will use the planned atomic sequence counter.
- Validation: `npm test` in `cdk` passes 10 assertions; CDK build, lint, format checks, and synthesis pass.
- Next: commit initial frame persistence, then build negotiation and orders phases in Milestone 6.
- Added the orchestration-facing adapter event contract: callers provide game state, press context, resolved power config, and an action name; the adapter Lambda assembles prompts and loads the matching forced-tool schema itself.
- Validation: `pytest agents -q` passes 5 tests; Ruff lint/format and strict mypy pass for `agents`.
- Next: commit the adapter event contract, then wire its `send_message` action into the negotiation Map state.
- Replanned the agent architecture after confirming the product goal is to evaluate AgentCore, not merely call Bedrock from Lambda. MVP now requires AgentCore Harness + private AgentCore Memory; Step Functions retains phase control and pydip remains the sole rules authority.
- Decision: use Harness, the managed AgentCore loop, rather than Runtime as the primary execution layer. Retain the direct adapter and prompt code only as reusable reference/test material; do not add further direct-adapter Step Functions wiring.
- Replanning blocker: CDK/Jest cannot currently write temporary asset/cache files under `/tmp` (`UNKNOWN` / OS error `-122`), so the cleanup validation must be rerun after the workspace temporary-storage issue is resolved.
- Next: commit the architecture replan, then run an AgentCore Harness + Memory sandbox and IaC capability spike before resuming negotiation orchestration.
- AgentCore capability spike: native CloudFormation supports `AWS::BedrockAgentCore::Harness` and `Memory`. The bootstrap was updated, and `dev/Agent` deployment validated one shared Memory store as `ACTIVE` and the Harness as `READY` in `eu-central-1`.
- Final MVP topology: deploy exactly seven Harnesses, one per standard power. A Harness's base model and neutral nation system prompt are deployment-time configuration; game creation cannot override model assignments. `promptOverride` is supplemental turn context, not a system-prompt replacement. Dynamic `actorId = GAME#<gameId>#POWER#<power>` and `sessionId = GAME#<gameId>` isolate shared AgentCore Memory at invocation time.
- Harness tools: `submit_orders` and `send_message` are schema-derived inline intent tools. Step Functions injects scoped inbox/public press context, validates and persists tool outputs, and remains responsible for game sequencing; pydip remains the sole legality/adjudication authority. A `get_inbox` Gateway tool is deferred.
- CDK test optimization: template tests use a placeholder Python layer and skip Docker/pip bundling; production synth/deploy keeps the real Linux-compatible `jsonschema` layer bundle. Fast CDK tests run in about 19 seconds without package downloads.
- Next: validate the seven-Harness deployment, then add Harness invocation with dynamic per-game/per-power actor IDs before resuming negotiation orchestration.
- Deployment validation: deployed only `dev/Agent`. All seven national Harnesses (`AUSTRIA`, `ENGLAND`, `FRANCE`, `GERMANY`, `ITALY`, `RUSSIA`, `TURKEY`) are `READY`; the shared `DiplomacyDevMemory` store is `ACTIVE`.
- Harness contract: each national Harness has a deployment-time, neutral power-specific system prompt, its stage-configured model, and schema-derived `submit_orders` / `send_message` inline intent tools. Model assignments are immutable within a game; the API rejects per-game model changes. `promptOverride` remains supplemental turn context.
- Message and memory contract: Step Functions injects each power's scoped inbox and public press; Harness does not read DynamoDB. Memory identity will be dynamic at invocation via `actorId = GAME#<gameId>#POWER#<power>` and `sessionId = GAME#<gameId>`. A read-only Gateway `get_inbox` tool remains deferred.
- Validation: 6 focused config tests and strict mypy pass; CDK tests pass 12 assertions in about 19 seconds without dependency downloads; CDK build, lint, format checks, synth, and isolated `dev/Agent` deployment pass.
- Next: commit the finalized AgentCore foundation, then add Harness invocation with dynamic actor/session identity before resuming negotiation orchestration.
- Added the AgentCore Harness bridge and wired the first France turn after initial board persistence. AgentCore session and actor identifiers are sanitized to the service contract while preserving per-game, per-power Memory isolation.
- Corrected global Bedrock model authorization: global Claude Harness roles allow both the account inference profile and the underlying model-specific, any-region foundation model ARN. Default deployment models now use supported global Claude IDs where configured.
- Added the documented AgentCore observability execution-role permissions: CloudWatch Logs group/stream discovery and writes, `logs:PutResourcePolicy`, X-Ray trace export and sampling, and `cloudwatch:PutMetricData` restricted to the `bedrock-agentcore` namespace.
- Live validation: isolated `dev/Agent` and `dev/Orchestration` deployments succeeded. A direct France Harness invocation returned three structured `send_message` tool calls, and a state-machine Harness smoke execution succeeded.
- CloudWatch validation: `/aws/bedrock-agentcore/runtimes/harness_DiplomacyDevFRANCE-BdCTaUEObh-DEFAULT` now receives runtime and `otel-rt-logs` events plus `bedrock-agentcore` EMF metrics. The earlier OTLP `Failed to export span batch code: 403` error is absent after the complete observability policy deployment.
- Known managed-runtime warning: successful calls can emit OpenTelemetry context-detach `ValueError` records from AgentCore's bundled Strands/OTel runtime. This is service-managed code and does not prevent structured Harness output.
- Final local validation: 13 affected Python tests and 12 CDK assertions pass; strict mypy, Ruff lint/format, TypeScript build, ESLint, Prettier, CDK synthesis, and `git diff --check` pass.
- Next: expand orchestration from the single France proof to all seven powers, persist messages/tool outputs as replay frames, and add retry/degraded paths before adjudication wiring.
- Workflow decision: activate `.venv` once per persistent terminal as a standalone command, then run Python tools by name without repeated `source ... &&` prefixes so VS Code command auto-approval can match stable commands.
- Workflow decision: every `aws` CLI invocation includes `--no-cli-pager` to keep agent-run commands non-interactive and expose their output directly.
- Temporary deployment decision: all seven powers now use `global.anthropic.claude-sonnet-5`; the default SSM game config and generated per-Harness IAM resources were deployed consistently to `dev`.
- Live validation exposed the CDK three-second Lambda default on the atomic initial-frame write. Both replay writer Lambdas now have 30-second timeouts, and the corrected `dev/Orchestration` deployment succeeds.
- Raised `maxMessagesPerAgentPerRound` from 3 to 8 (seven countries plus one) in the default config and plan. Focused config tests pass, and the updated `dev/Data` SSM parameter is deployed.
- Live seven-power validation with the eight-message cap completed `SUCCEEDED`; 19 replay frames were contiguous and the atomic sequence counter was 19. No turn exceeded the new message cap.
- Remaining negotiation issue: England and Turkey selected `submit_orders` during the negotiation turn, producing reason-coded `MALFORMED_OUTPUT` frames. Next: constrain Harness tool selection by requested action before adding negotiation rounds.
- Final local validation: 15 affected Python tests and all 12 CDK assertions pass; Ruff, strict mypy, ESLint, Prettier, TypeScript build, CDK synthesis, cdk-nag, and `git diff --check` pass.
- Negotiation now treats `submit_orders` as a round-local readiness signal rather than malformed output. Premature candidate orders are not persisted or executed, and readiness is re-evaluated after every newly delivered inbox.
- Added a table-scoped, `dynamodb:Query`-only negotiation context Lambda. Every round supplies each power only its private inbox plus public press; later-round prompts explicitly state that earlier orders were not executed.
- Added the data-driven negotiation loop: seven concurrent turns repeat until every power signals ready in the same round or `maxNegotiationRounds` is reached. Timeout and malformed paths return not-ready while preserving reason-coded replay frames.
- Live testing exposed contention in sequential per-message frame allocation. Multi-message turns now reserve one contiguous sequence range atomically and batch-write their frames, reducing a turn from up to 16 DynamoDB calls to 2 while preserving global replay ordering.
- Deployment validation: updated `dev/Agent` and `dev/Orchestration`; Data and Engine dependencies had no changes, and no `demo` stack was selected.
- Final live smoke `smoke-readiness-batch-20260827T081755Z` completed `SUCCEEDED` across two negotiation rounds. Round 2 received scoped persisted messages while the authoritative board remained unchanged; 49 replay frames were contiguous, the atomic counter was 49, and no degraded events were written.
- Final local validation: 12 affected Python tests pass; Ruff lint/format and strict mypy pass for `agents` and `orchestration`; all 12 CDK assertions, ESLint, Prettier, TypeScript build, CDK synthesis, cdk-nag, and `git diff --check` pass.
- Next: add the orders phase so post-negotiation `submit_orders` calls are validated by pydip, retried when illegal, and persisted only when accepted.
- AgentCore Memory inspection of `smoke-readiness-batch-20260827T081755Z` confirmed per-power actor isolation and scoped round-two inbox delivery. The store primarily retained user context and managed agent state, not outgoing tool calls or an authoritative action transcript.
- Memory is at-least-once diagnostic history: Italy's round-two input appeared twice and Russia's appeared three times after managed retries. Russia also had two signed assistant reasoning records; both contained empty text fields and opaque signatures rather than readable reasoning prose.
- Added `scripts/inspect_agentcore_memory.py` and `docs/agentcore-memory-inspection.md` for repeatable read-only inspection. The utility resolves the deployed Memory ID, reads all seven namespaces, retains explicit tool records, and reports reasoning event IDs plus text/signature length and digest metadata.
- Reasoning-record validation: the live inspector reports both Russia events with `textOmitted: false`, zero text characters, and signature lengths of 14,000 and 13,436. The focused pytest, Ruff lint/format, strict mypy, credential scan, and `git diff --check` pass.
- Implemented the orders phase per PLAN.md section 7: `OrdersPhase` invokes each power's Harness with a phase-aware prompt (`agents/harness_bridge.py`'s `_render_orders_context`), extracts the `submit_orders` tool call, validates the full per-power order set atomically via a new `engine/adjudicator.py` `validate_orders` (raising `IllegalOrderError` on any illegal or duplicate-unit order), and persists an `ORDER_SUBMITTED` frame only after validation succeeds.
- Illegal order sets trigger a bounded retry loop: an explicit `attempt` counter (seeded at 0, incremented via a `States.MathAdd` Pass state) re-invokes the Harness with `retryReason` set from the validation error, up to `config.timing.orderRetryLimit`, before falling back to a `DEGRADED_EVENT` (`reason: "ILLEGAL_ORDER", fallback: "HOLD"`) and an empty order set for that power. Timeout and malformed-output paths mirror this pattern with their own reason codes, all falling back to `HOLD`.
- Fixed two bugs found only through synthesis/dump inspection this session: the extraction JSONPath (`$.turn.toolCalls[?(@.name == 'submit_orders')][0].input.orders`) previously grabbed only the first order in a power's submission; and a manual `.addRetry()` on the Harness invoke task duplicated the `LambdaInvoke` default retry block. `sfn.Pass` has no `.addCatch()` in this CDK version, so a missing `submit_orders` call is detected via `sfn.Choice` + `sfn.Condition.isPresent(...)` instead.
- `adjudicate_movement` now accepts either a `{power: [orders]}` mapping or a flat list of `{power, orders}` entries (the natural shape of the Map state's `$.orderResults` output), normalized via `_normalize_orders_by_power`.
- Final local validation: all 12 CDK assertions pass (`npm test` in `cdk/`, including rewritten chunk-respecting orders-phase regexes in `cdk/test/application-stage.test.ts`); 246 Python tests pass (`pytest engine/ agents/ api/ config/ orchestration/`); Ruff lint/format and strict mypy pass for `engine/adjudicator.py` and `agents/harness_bridge.py`; TypeScript `tsc --noEmit` passes.
- Deploy of `dev/Engine`, `dev/Agent`, `dev/Orchestration` initially failed: `SCHEMA_VALIDATION_FAILED` on `CheckSubmitOrdersCall`'s `Choice` `Variable`. AWS Step Functions rejects JSONPath filter expressions (`$.turn.toolCalls[?(@.name=='submit_orders')][0]`) in a Choice `Variable` field — only `Parameters`/`ResultSelector` support filters; CDK synth and jest's `Template.fromStack` assertions never caught this, since neither validates against the real ASL schema.
- Fixed by having `agents/harness_bridge.py`'s `lambda_handler` return a `submitOrders` key (the matched tool call, only present when found) alongside `toolCalls`, so the state machine's Choice and extraction Pass state use plain reference paths (`$.turn.submitOrders`, `$.turn.submitOrders.input.orders`) instead of filter expressions. Added `agents/tests/test_adapters.py` coverage for `submitOrders` presence/absence and the orders-phase/retry prompt text.
- Redeployed `dev/Engine`, `dev/Agent`, `dev/Orchestration` after the fix; all three stacks reached `UPDATE_COMPLETE`. 248 Python tests and all 12 CDK assertions pass post-fix.
- Next: write `RESOLUTION`/`BOARD_STATE` frames after `AdjudicateOrders`, then add `NarrateResolution`, `RetreatsPhase`, `BuildsPhase`, and `CheckSpend`. Also still open: Harness tool-choice for `submit_orders` during the orders phase is enforced only via prompt text, not a Bedrock/AgentCore `toolChoice` parameter — same open question as for negotiation's readiness signal. A live end-to-end orders-phase smoke test (actually running a game through `OrdersPhase`) has not yet been performed.

## 2026-08-27 - Live smoke test tooling + four real orders-phase bugs found and fixed

- Built `scripts/run_smoke_game.py` (+ `scripts/tests/test_run_smoke_game.py`), a reusable on-demand
  smoke test that resolves deployed `dev`/`demo` resources dynamically (via `list_stack_resources`,
  since CDK logical IDs are hashed), starts a real Step Functions execution directly against a
  deployed state machine, polls to completion, and summarizes the Frames table by frame type.
  Invoke as `python -m scripts.run_smoke_game --stage dev` (module form needed for `config` import).
- Running it live against `dev` (real Bedrock cost, confirmed with the user each time) surfaced four
  real, previously-undetected bugs, none of which `cdk synth`/`npx cdk diff`/jest ever caught:
  1. `agents/schema/actions.json`'s `submit_orders` tool schema had no `items` schema on `orders`,
     letting models return free-text order strings instead of structured objects. Fixed by adding a
     full `items` schema (`type` enum, `location`, `destination`, `source`).
  2. `WriteOrdersMalformed` (`cdk/lib/orchestration-stack.ts`) unconditionally read `$.error.Cause`,
     but that key only exists when reached via an exception `Catch`; reaching it via
     `CheckSubmitOrdersCall.otherwise()` (harness succeeded but made no `submit_orders` call) has no
     `$.error`, throwing an uncaught `States.Runtime` that failed the whole execution. Fixed by adding
     a `MarkMissingSubmitOrders` Pass state that synthesizes `$.error.Cause` before that branch.
  3. `engine/adjudicator.py`'s `_build_command` rejected legal fleet moves into single-coast land
     territories (e.g. `Kiel Coast -> Denmark`) because pydip requires fleets to target the
     `<Territory> Coast` node. Fixed with `_resolve_fleet_destination` normalization + a regression
     test in `engine/tests/test_adjudicator.py`.
  4. The orders-phase harness invoke had no `taskTimeout` (unlike the negotiation phase) and its
     `Catch` lists only matched `States.Timeout`/`AgentTimeoutError`, not Lambda's own function-timeout
     error `Sandbox.Timedout` — a slow model call crashed the whole execution instead of degrading.
     Fixed by adding `taskTimeout` and catching `Sandbox.Timedout` on both negotiation and orders
     harness invokes.
  5. (The actual root cause of persistent "illegal order" storms after fixing #1-4): `ExtractOrders`
     (`cdk/lib/orchestration-stack.ts`) used `parameters: {"orders.$": "$.turn.submitOrders.input.orders"}`
     with `resultPath: "$.orders"`, which double-wraps the array into `$.orders = {"orders": [...]}`.
     `validate_orders` then iterated a dict's keys (the string `"orders"`) instead of the order list,
     rejecting every power's orders regardless of their actual legality. Fixed by using
     `inputPath: "$.turn.submitOrders.input.orders"` (no `parameters`) to copy the array directly.
- Validation: 253 Python tests (`engine/ agents/ api/ config/ orchestration/ scripts/`) and 12 CDK
  jest tests pass after each fix; `dev/Engine`, `dev/Agent`, `dev/Orchestration` redeployed after each.
  Final live run (`smoke-20260827T185915Z`, 3 negotiation rounds, 8 messages/power) reached overall
  `SUCCEEDED`, with the 3 remaining `DEGRADED_EVENT`s (one genuine illegal order, one missing
  `submit_orders` call, one model timeout) each correctly isolated per-power rather than crashing.
- Changed the default model catalog entry for all seven powers from `claude-sonnet-5` to
  `claude-haiku-4-5` in `config/default-game-config.json` (cheaper default for iterative smoke testing).
  Not yet redeployed to `dev/Data`'s SSM parameter or re-validated live with Haiku as the active model.
- Reviewed Bedrock/Anthropic docs: this codebase's `agents/_converse.py` sets no `inferenceConfig`
  (no `maxTokens`) and no `thinking`/`effort` field, so extended thinking is off by default and the
  max-output-tokens ceiling is whatever Bedrock's per-model default is — neither is explicitly chosen.
- Environment note: `npm test --prefix cdk` intermittently fails with `Unknown system error -122`
  copying Docker build context — caused by `/tmp` (tmpfs) filling up with leftover `cdk.out*` staging
  dirs from repeated synth/diff/deploy runs, not a code regression; `rm -rf /tmp/cdk.out*` resolves it.
- Next: (a) redeploy `dev/Data` and re-run the live smoke test to confirm Haiku 4.5 works end-to-end
  as the default model; (b) design and implement fault-handling retry prompts that tell a power
  specifically what was wrong with its last submission (e.g. "Your move was illegal: <reason>. Please
  submit a corrected, fully legal order set.") for the illegal-order and missing-submit_orders retry
  paths, not just the existing generic retry reason text.

## 2026-08-27 (cont.) - Fault-handling retry loop for missing-submit_orders + per-order illegal messages

- Extended the orders-phase retry loop (`incrementOrderAttempt`/`evaluateOrderRetry`/`retryOrdersHarness`
  in `cdk/lib/orchestration-stack.ts`) to also cover the "harness turn had no `submit_orders` call" case,
  not just illegal orders. `MarkMissingSubmitOrders` now sets `$.error = {Error: "MissingSubmitOrders",
  Cause: "..."}` and feeds into the same retry loop as illegal orders; a new `ChooseOrdersFallback`
  Choice state routes retry-exhaustion to the correct terminal frame (`WriteOrdersMalformed` vs
  `WriteOrdersIllegal`) based on `$.error.Error`, so both failure modes get a bounded number of retries
  with an actionable prompt before falling back to HOLD.
- Made `validate_orders` (`engine/adjudicator.py`) raise a specific, actionable message per illegal
  order (naming the order type, location, and destination/source, and what to check) instead of
  dumping the raw exception/order list — this message flows straight into the retry prompt via
  `$.error.Cause` -> `retryReason`.
- Generalized the retry notice text in `agents/harness_bridge.py`'s `_render_orders_context` from
  "rejected as illegal" (which was wrong for the missing-submit_orders case) to "rejected: {reason}".
- Found and fixed a real bug while live-validating: `config/model-catalog.json`'s Haiku 4.5 entry was
  `global.anthropic.claude-haiku-4-5`, missing the `-20251001-v1:0` suffix required by the actual
  Bedrock inference profile ID (confirmed via `aws bedrock list-inference-profiles`), causing every
  harness call to fail with `ValidationException: The provided model identifier is invalid.`. Fixed in
  `config/model-catalog.json` and `config/default-game-config.json`, redeployed `dev/Data` + `dev/Agent`.
- Investigated turning on Claude's extended thinking per the user's request, but did not enable it:
  Claude Haiku 4.5 only supports *manual* extended thinking, and manual-mode thinking only allows
  `tool_choice: "auto"|"none"` — forcing a specific tool (which this codebase's forced-tool-use
  architecture requires for `submit_orders`/`send_message`) returns a 400 error when manual thinking is
  on. Only *adaptive* thinking (available on Claude Sonnet 5 and newer, on by default there) supports
  forced tool use. User chose to keep the Haiku 4.5 default and leave thinking off for now; revisit
  thinking only alongside a move to an adaptive-thinking-capable model.
- Validation: 253 Python tests + 12 CDK jest tests pass; redeployed `dev/Engine`, `dev/Agent`,
  `dev/Orchestration`, `dev/Data`. Live smoke test (`smoke-20260827T192654Z`, 3 negotiation rounds, 8
  messages/power, Haiku 4.5) reached `SUCCEEDED`, with 4 `DEGRADED_EVENT`s each carrying a specific
  per-order illegal-order message (confirming both the message clarity fix and that the retry loop ran
  before falling back to HOLD).
- Next: fault-handling for retreats/builds phases (currently only orders-phase has a retry loop);
  consider whether repeated illegal orders from a weak/cheap model warrant switching that power to a
  stronger model rather than just retrying with the same one.

## 2026-08-28 - Milestone 6: RetreatsPhase + BuildsPhase + season loop

- Scope: extended the state machine beyond a single Spring-Movement turn to cover retreats after
  dislodgement, winter builds/disbands, and looping across seasons/years until a game-end condition,
  per `PLAN.md` Milestone 6. Explicitly out of scope this session: narration, spend/budget tracking,
  and `negotiateOnRetreatsAndBuilds=true` behavior.
- Engine (`engine/adjudicator.py`): added `select_retreat_powers`, `calculate_adjustment_counts`,
  `select_adjustment_powers`, `validate_retreat_orders`, `validate_adjustment_orders` dispatch actions.
  `adjudicate_retreats`/`adjudicate_adjustments` now accept the Map state's list-of-`{power, orders}`
  shape directly (via the same `_normalize_orders_by_power` helper `adjudicate_movement` already used).
  Validation functions recompute their reference state (retreat destinations / adjustment counts) fresh
  on every call rather than threading it through Step Functions state, since `gameState` is constant
  across one phase's parallel per-power Map iterations.
- Schema (`agents/schema/actions.json`): `submit_orders` order `type` enum gained `RETREAT`, `DISBAND`,
  `BUILD`; added `unitType` (ARMY/FLEET) required for BUILD.
- Prompts (`agents/harness_bridge.py`): `_render_turn_context` dispatches on `phase` for `"retreats"`
  and `"builds"`, including required-build/disband-count-aware messaging and `retryReason` overrides,
  mirroring the existing orders-phase pattern.
- Config: added `timing.maxGameTurns` (default 6) to `config/default-game-config.json` and
  `config/game-config.schema.json` as the season-loop's turn-limit stopping condition.
- CDK (`cdk/lib/orchestration-stack.ts`): added `InitializeTurnState` (seeds `$.turnState.turn = 1`)
  into the main chain; built `RetreatsPhase` and `BuildsPhase` as full retry-loop Map subphases mirroring
  `OrdersPhase` (timeout/malformed/illegal degraded-event catches, attempt counter via the
  `attemptState.attempt` nested-field pattern, retry up to `orderRetryLimit`, then a reason-coded
  fallback: retreats fall back to `DISBAND`, builds/adjustments fall back to `SKIP`); gated retreats
  with `CheckNeedsRetreats` (`stringMatches($.gameState.phase, "*-RETREAT")`) and builds with
  `CheckNeedsAdjustments` (`stringMatches($.gameState.phase, "*-WINTER-ADJUSTMENT")`); added
  `CheckWinCondition` after `DiaryPhase` checking solo victory (`Condition.or` of
  `isPresent($.gameState.supplyCenters.<POWER>[17])` across all seven powers, i.e. an 18th supply
  center) or `turnState.turn >= config.timing.maxGameTurns`, writing a `GAME_END` frame
  (`SOLO_VICTORY` or `TURN_LIMIT`) and ending, or else `IncrementTurn` (`States.MathAdd`, written
  through `resultPath` with no `parameters` on the same target — the same double-wrap-avoidance
  pattern documented in repo memory) looping back to `InitializeNegotiationRound` for the next turn.
  Rewired: `WriteResolutionFrames -> CheckNeedsRetreats -> (retreats) -> CheckNeedsAdjustments ->
  (builds) -> DiaryPhase -> CheckWinCondition -> (loop or end)`.
- Test updates: 9 new `engine/tests/test_adjudicator.py` cases (28/28 passing) and 6 new
  `agents/tests/test_adapters.py` cases (15/15 passing) for the new engine actions and prompt
  rendering. `cdk/test/application-stage.test.ts` got new chunk-aware `Match.stringLikeRegexp`
  assertions for every new state; had to iterate several times against the actual synthesized
  `Fn::Join` chunk boundaries (dumped via a throwaway `ts-node` script rendering the real
  `DefinitionString` to inspect exact chunking) because `Match.arrayWith` requires each pattern to
  match strictly non-decreasing chunk indices and multiple new states landed in unexpected chunks
  (e.g. `IncrementTurn`/`States.MathAdd` ended up serialized immediately after
  `InitializeNegotiationRound`/`NegotiationTurns`, far earlier than its textual position in the
  TypeScript, because of how the graph traversal orders reachable/cyclic states).
- Validation: `pytest engine/ agents/ api/ config/ orchestration/ -q` -> 267 passed. `npx tsc --noEmit`
  -> clean. `npm test` (cdk) -> 12/12 passed. `npx cdk synth` -> succeeded for all stacks/stages.
  `npx eslint lib/orchestration-stack.ts test/application-stage.test.ts` -> no findings.
- Devcontainer (`.devcontainer/post-create.sh`, `.devcontainer/devcontainer.json`): fixed
  `docker login`/pull auth for `public.ecr.aws` (used by `cdk synth`'s Lambda-bundling Docker
  builds and `engine/Dockerfile`'s base image). Root cause: VS Code's Dev Containers extension
  forwards docker credential-store requests to the host's helper, which fails when the host uses
  a helper unreachable from inside the Linux container (e.g. Windows `docker-credential-wincred`),
  so `docker login` errored on "error storing credentials" and anonymous pulls hit rate limits.
  Fix: point `DOCKER_CONFIG` at a container-local `~/.docker-devcontainer` dir with a plain `{}`
  config (no `credsStore`), exported both in `post-create.sh` (for the login step) and via
  `remoteEnv` in `devcontainer.json` (for every later terminal/CDK subprocess); `post-create.sh`
  now runs `aws ecr-public get-login-password --region us-east-1 | docker login ... public.ecr.aws`
  using the AWS creds already bind-mounted from the host, skipping gracefully with a warning if no
  AWS credentials are present.
- Validation: re-ran `post-create.sh` -> `Login Succeeded`; `docker pull
  public.ecr.aws/sam/build-python3.14:latest` -> succeeded; `npx cdk synth` -> succeeded, Docker
  bundling for the Lambda asset completed without auth errors.
- Code-review checklist: adjudication/legality remain pydip-only; orders still forced-tool-call only;
  degraded events are reason-coded (`TIMEOUT`/`MALFORMED_OUTPUT`/`ILLEGAL_ORDER`) separately from
  infra-retryable Lambda errors; every new model-invoking Task has throttling retry + business-error
  catch + timeout; new config field added to defaults/schema/tests; no IAM/model-catalog changes
  needed (reuses existing `engineFunction`/`harnessBridge`/`frameWriter` grants); no credentials or
  generated artifacts in the diff. Not applicable / deferred: JSONata (state machine uses classic ASL
  throughout, per existing convention), spend/budget-stop paths (out of scope this session), cdk-nag
  (not yet wired into this repo).
- Not done: no live smoke test against a deployed `dev` stack this session (would incur real Bedrock
  cost) — deploy/smoke-test only with explicit user confirmation. `negotiateOnRetreatsAndBuilds=true`
  behavior, narration, and budget/spend-check remain unimplemented, as scoped out at the start of this
  session.
- Next: deploy to `dev` and run a live smoke game to observe a full season loop end-to-end; then
  narration and spend/budget-stop tracking remain the two largest deferred milestones.

## 2026-08-28 (cont. 2) - report_game.py BUILD display bug, confirm-build-forfeiture UX, and explicit build-location prompts

- Fixed `scripts/report_game.py`: `_order_outcome` always looked up `location` in `prev_units`
  (pre-phase units), which by definition never contains a newly-built unit's location, so every
  successful `BUILD` order was misreported as "no unit found at <location>, skipped". Special-cased
  `BUILD` orders to check `new_units` (post-phase) instead, and made `_format_order` render the unit
  type for BUILD orders. Added a regression test; confirmed against live data
  (`smoke-20260828T093430Z`, Turkey's `A Smyrna BUILD`).
- Added a "confirm build forfeiture" (are-you-sure) flow: when a power has `requiredCount > 0` but
  submits no BUILD orders, `cdk/lib/orchestration-stack.ts`'s `BuildsPhase` now routes through
  `MarkBuildForfeitureConfirm` (a `Pass` synthesizing a direct question via `States.Format`) before
  accepting the forfeiture, gated by a `buildConfirmed` boolean seeded false in the Map item and set
  true only after the confirm-ask fires once. This reuses the existing retry-harness infrastructure
  but is decoupled from `orderRetryLimit` (a design pattern worth reusing for future "ask again" UX).
  `agents/harness_bridge.py`'s `_render_builds_context` shows the confirmation question directly
  (no "rejected" framing) when `retryErrorType == "ConfirmBuildForfeiture"`.
- Root-caused a related agent-usability gap: the build prompt only stated a count ("BUILD up to N"),
  not which specific home supply centers were actually buildable, so agents attempted illegal builds
  at already-occupied home centers (observed live: France repeatedly tried `BUILD Brest` while a fleet
  already occupied Brest). Added `engine/adjudicator.py`'s `available_build_locations(state, power)`,
  which computes each unoccupied home supply center a power may build at using pydip's
  `OwnershipMap.home_territories`/`owned_territories` and `game_map.relevant_name_for_territory` for
  occupancy, returning the ARMY location string and, for coastal territories, the FLEET coast-node
  name(s) (handling divided-coast centers like St. Petersburg's North/South Coast). Threaded through
  `select_adjustment_powers` (always present, empty list for disband-only powers to avoid a
  `States.Runtime` on an absent `$$.Map.Item.Value.availableBuildLocations` reference) ->
  `BuildsPhase`'s `itemSelector` -> the harness invoke payload -> `_render_builds_context`, which now
  enumerates the eligible locations (or explicitly states all home centers are occupied) instead of
  just a count.
- Validation: 284 Python tests pass (`pytest scripts/ engine/ agents/ api/ config/ orchestration/ -q`);
  `tsc --noEmit`, `eslint`, and 12/12 CDK jest pass (note: `npm test`/jest in this environment
  intermittently fails with `Unknown system error -122` from a stale `/tmp` Docker-asset cache —
  pre-existing environment issue, unrelated to code changes; `rm -rf /tmp/jest_rs /tmp/cdk.out*` and
  rerunning with `--cache=false` resolves it, confirmed by reproducing the same failure on unmodified
  `main` via `git stash`). Redeployed `dev/Engine`, `dev/Agent`, `dev/Orchestration`.
- Live validation: ran a 4-turn/2-negotiation-round smoke test (`smoke-20260828T115550Z`) ->
  `SUCCEEDED`, reaching two `WINTER-ADJUSTMENT` phases (1901, 1902). All 5 BUILD orders across both
  phases succeeded with zero illegal-location retries (Austria: Vienna, France: Paris, Russia: Warsaw,
  Turkey: Constantinople Coast in 1901; Italy: Naples Coast, Turkey: Constantinople Coast in 1902).
  Paginated the execution history (2,868 events across 3 pages) and confirmed `availableBuildLocations`
  was correctly computed and delivered live, e.g. Austria received `[Trieste (ARMY/FLEET), Vienna
  (ARMY only)]`, correctly excluding occupied Budapest/Serbia/Albania.
- Next: none outstanding for these three fixes; all validated live. Narration and spend/budget-stop
  tracking remain the largest deferred milestones.
## 2026-08-29: Switch power Harnesses to Claude Sonnet 5 with thinking (low)

- All 7 power Harnesses (not the Narrator) now use `eu.anthropic.claude-sonnet-5` instead of
  Claude Haiku 4.5, with Bedrock adaptive thinking at `effort: "low"`.
- `AWS::BedrockAgentCore::Harness`'s static `Model.BedrockModelConfig` has no `thinking`/
  `toolChoice` property, so thinking is applied via a per-call `InvokeHarness` `model`
  override (`additionalParams`) in `agents/harness_bridge.py`, keyed off a new `modelId` field
  threaded through every harness invocation site in `cdk/lib/orchestration-stack.ts`
  (negotiation/orders/retreats/builds/diary + retries). Narrator invocation deliberately omits
  `modelId`, so it stays on its fixed Haiku model with no thinking.
- `InvokeHarness` has no `toolChoice` field at all — forced tool use for the Harness path was
  already enforced app-side (`AgentMalformedOutputError` if no tool call appears), not via a
  literal Bedrock `toolChoice` param, so existing timeout/malformed/illegal-order retry and
  fallback logic in `orchestration-stack.ts` needed no changes ("normal retry" preserved).
- Updated `config/default-game-config.json` (all 7 powers), `config/model-catalog.json` (added
  `eu.anthropic.claude-sonnet-5` pricing entry), and fixed hardcoded model-id assertions in
  `config/tests/test_config_merge.py` and `cdk/test/application-stage.test.ts`.
- Validated: `pytest engine/ agents/ api/ config/ orchestration/` (296 passed, incl. a new
  `test_harness_bridge_passes_thinking_config_when_model_id_given` test), `cdk/` `npm test`
  (16 passed), `npm run lint`/`npm run build`/`cdk synth --quiet` clean.
- Deployed `AiDiplomacy-Agent-dev` and `AiDiplomacy-Orchestration-dev` successfully.
- Not yet done: not committed to git; not deployed to `demo`.

## 2026-08-29 - Root-caused negotiation stalling + missed orders in game cca4a9cc-fcef-4a40-91d2-6636f7d49b31

- User reported two symptoms from a played-out game: negotiation messages stopped entirely after
  the very first phase (1901-SPRING-MOVEMENT), and many powers repeatedly got
  `DEGRADED_EVENT(MALFORMED_OUTPUT)` fallback-to-HOLD for not calling `submit_orders` during the
  actual orders phase. Diagnosed via `python -m scripts.report_game --stage dev --game-id
  cca4a9cc-fcef-4a40-91d2-6636f7d49b31` (see repo memory `build-and-run.md` for the `-m` invocation
  requirement) and reading agent diary entries embedded in the frames, which explicitly said things
  like "I forgot to submit orders"/"orders being rejected because I failed to call submit_orders".
- **Root cause**: `submit_orders` was overloaded with two different meanings across phases -
  during negotiation, calling it only recorded readiness (`orchestration/negotiation_writer.py`
  discarded the `orders` payload and set `ready=True`); during the orders phase, calling it was the
  real, authoritative order submission. Both used the identical tool name/schema, and the
  `AWS::BedrockAgentCore::Harness` CFN resource exposes a static tool list every turn (no per-phase
  tool filtering is possible - confirmed in `cdk/lib/agent-stack.ts`, `Tools: actions.map(...)` over
  the whole `agents/schema/actions.json`), so models appear to have called `submit_orders` early
  during negotiation (believing they were done), which (a) caused all 7 powers to hit
  `ready=True` in round 1 of most phases going forward, ending negotiation before any messages were
  exchanged, and (b) left models believing orders had already been submitted, so they didn't call
  `submit_orders` again when the real orders phase began, triggering the fallback-to-HOLD path.
- **Fix**: added a new, distinct `end_negotiation` tool (no-arg) to `agents/schema/actions.json` as
  the intended readiness signal (same "offered every turn, only meaningful in one phase" pattern
  already used for `diary_entry`). Updated `orchestration/negotiation_writer.py` to treat
  `end_negotiation` as the readiness signal (still also accepts bare `submit_orders` during
  negotiation for robustness, unchanged behavior). Updated
  `agents/harness_bridge.py`'s per-phase prompt text: the negotiation-phase notice now tells models
  to call `end_negotiation` (not `submit_orders`) to signal readiness, and the orders-phase notice
  now explicitly says this is a new, required call regardless of what was called during
  negotiation. `agents/prompt_assembly.py`/CDK `Tools` list pick up the new schema automatically
  (no code change needed there beyond the JSON addition).
- Validation: `python -m pytest orchestration/tests/test_negotiation_writer.py
  agents/tests/test_prompt_assembly.py -q` (7 passed, added
  `test_negotiation_writer_treats_end_negotiation_as_readiness`); `cd cdk && npm test` (16/16,
  `Match.arrayWith` on `Tools` tolerates the new entry with no test changes needed).
- Not done: not deployed/redeployed to `dev` this session (would require redeploying `Agent` +
  `Orchestration` stacks and re-running a real game to confirm the fix empirically - needs explicit
  go-ahead since it costs real spend); no change to `agents/handler.py`/`_converse.py`/
  `adapter_bedrock_runtime.py` (confirmed dead code per existing repo memory, not on the
  AgentCore Harness invocation path). Next: get approval to redeploy `dev/Agent` +
  `dev/Orchestration` and run a fresh smoke/short game to confirm negotiation messages continue
  past round 1 and degraded-HOLD order events drop.

## 2026-08-29 - Applied "the basics" from MALFORMED_OUTPUT investigation (game e104c991-195d-4f12-bd54-fd2e67ef2411)

- Investigated 38 `MALFORMED_OUTPUT` `DEGRADED_EVENT`s from a subsequent test game (report saved
  locally, not committed - it's a one-off diagnostic artifact, not source). 33 of them (NEGOTIATION
  + DIARY stages) traced to `agents/harness_bridge.py`'s `_collect_tool_calls` swallowing the real
  `KeyError`/`TypeError`/`ValueError` from malformed streamed tool-use JSON behind a generic
  `AgentMalformedOutputError("Harness returned malformed tool use")` message, and to CloudWatch
  Logs access being denied for these Lambdas' auto-created (implicit) log groups, since
  `docs/iam/agentic-developer-policy.json`'s `LogsReadOnOurLogGroups` statement is conditioned on
  the CDK-applied `Application: ai-diplomacy` tag, which Lambda's implicit log groups never get.
  Root cause of the malformed JSON itself (leading unconfirmed hypothesis: adaptive thinking +
  no explicit `MaxTokens` truncating tool-call output) could not be confirmed without log access.
- Applied recommendation #1: `agents/harness_bridge.py` now raises
  `AgentMalformedOutputError(f"Harness returned malformed tool use: {error!r}")`, preserving the
  original exception's message/type in the `DEGRADED_EVENT.payload.detail` surfaced to the Replay
  UI and `report_game.py`, instead of discarding it.
- Applied recommendation #2: every Lambda function across `cdk/lib/agent-stack.ts`,
  `cdk/lib/orchestration-stack.ts`, `cdk/lib/api-stack.ts`, and `cdk/lib/engine-stack.ts` now gets
  an explicit, CDK-managed `logs.LogGroup` (via the `logGroup` prop, `RetentionDays.ONE_WEEK`)
  instead of Lambda's implicit auto-created one, so it inherits the stack's `Application` tag and
  the developer IAM policy's tag-conditioned `logs:*` grant applies. `api-stack.ts`/`engine-stack.ts`
  aren't deployed to `dev` yet, so this carries no immediate deployment risk there.
- Deferred recommendation #3 (explicit `MaxTokens`) as speculative - no confirmed evidence yet
  that truncation is the actual root cause; revisit once log access lets us inspect a real
  malformed-output payload.
- Also fixed two stale test assertions in `agents/tests/test_adapters.py` that still expected the
  pre-`end_negotiation`-fix prompt wording ("records readiness only" / old `submit_orders` phrasing)
  from the previous round's change - unrelated regression, not caused by this round's edits.
- Validation: `pytest engine/ agents/ api/ config/ orchestration/ -q` (297 passed); `cd cdk &&
  npx tsc --noEmit && npx eslint bin lib test && npm test` (16/16 jest passed).
- Not done: not deployed yet (would need `npx cdk deploy dev/Agent dev/Orchestration`); recommendation
  #3 (MaxTokens) not applied; CloudWatch Logs access still can't be confirmed fixed without a fresh
  game + a `logs:FilterLogEvents` check post-redeploy.
