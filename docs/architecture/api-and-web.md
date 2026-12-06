# API, Auth, and Web SPA

## API layer

- `POST /games` (`lib/api/create_game.py`): fetch default config from SSM, deep-merge with the
  partial `GameConfig` body, validate against `game-config.schema.json`, run a pre-flight cost
  estimate (below), write the `Games` META item, `StartExecution` on the state machine with the
  resolved config as input, return `gameId`.
- `GET /games/{gameId}`: return the META item (status, resolved config, spend so far).
  Its `spendBreakdown` (`total`, `byPower`, `byPhase`) aggregates the frames' `tokenUsage` once per
  logical turn: turns, model calls, tokens and an estimated `costUsd` priced from the model
  catalog (`unpricedLogicalTurns` counts turns whose model has no complete pricing). The
  authoritative spend is `totalSpendUsd`. Computing it reads every frame, so once a game is
  `COMPLETED`, `FAILED`, `ABORTED` or `BUDGET_STOPPED` the first read caches it on the META item
  (`spendBreakdownJson`) and later reads skip the frames; running games recompute on each call.
  The cached cost is therefore an estimate as of that first read.
- `GET /games/{gameId}/frames?cursor=...&limit=...`: paginated frame reader, used by the replay
  viewer. `limit` defaults to and is capped at 1000 frames (DynamoDB also stops a page at 1 MB), so
  a typical game loads in a few requests. The Replay page requests frames concurrently with the
  game detail and renders after the first page, appending later pages as they arrive (live polling
  starts once loading finishes). The Lambdas behind this and `GET /games/{gameId}` run at 1024 MB (they are CPU-bound
  on DynamoDB deserialization) and the REST API compresses responses over 1 KB.
- `GET /games`: list games (for a game history view).
- `POST /games/{gameId}/abort`: calls `StopExecution` on the game's state machine execution;
  writes an `ABORTED` frame.
- All routes sit behind a Cognito User Pool authorizer (authN: API Gateway verifies the Bearer
  token and passes `claims.cognito:groups` through into
  `event["requestContext"]["authorizer"]["claims"]`).
- Authorization (authZ) is per-route and group-based, enforced in each handler via
  `lib/api/authz.py` (`require_role(event, {CREATOR})` / `{CREATOR, VIEWER}`) rather than by an
  API Gateway policy — see the permission matrix in the Cognito section below. API Gateway's
  Cognito authorizer is all-or-nothing per route, which cannot express "one user pool, two roles,
  seven routes with different required roles"; the handler-side check is the minimal unit of
  custom code and is fully covered by `lib/api/tests/test_authorization.py`.
- CORS: the allowed origin is the CloudFront domain serving the Cloudscape SPA, with the Cognito
  auth header allowed.

**Pre-flight cost estimate** (in `create_game`, before `StartExecution`; `lib/api/cost_estimate.py`):
priced from measured tokens per model per logical turn, not guesses. For every power the
estimator walks `maxGameTurns` years (spring and fall movement plus winter adjustment) and adds the
turns a power takes in each: `maxNegotiationRounds` negotiation turns per movement phase, a diary
entry, and an order turn (plus rare retreats), with one Narrator turn per movement phase. Each turn's
tokens come from `lib/config/model-cost-profile.json`: per model and turn kind, the prompt (and the
cache-read/write part of it) grows linearly with the season index because the agent's session history
accumulates, capped at the largest size observed, plus the mean output. Prices still come from
`model-catalog.json`; powers on subscription billing are left out of the USD estimate. Models without
measurements use a pooled default profile. The reported
min/max is the expected cost scaled by the p10/p90 of actual/estimated cost over completed games.
If `budget.maxSpendUsd` is below the minimum or more than 5x the maximum, the response includes a
warning rather than silently proceeding.

Regenerate the profile after changing prompts, models or defaults that move token usage:
`PYTHONPATH=lib python -m scripts.build_cost_profile --stage prod --stage dev --prompt-version v2`
(reads each stage's Games and Frames tables; games recorded before token telemetry are skipped, and
`--prompt-version` keeps only games run with the current prompts so the profile reflects the current
context growth).

## Cognito

- One User Pool, **admin-created users only** (no self-signup) — appropriate for an internal demo.
- App client for the Cloudscape SPA: hand-rolled Hosted UI OAuth2 Authorization Code + PKCE client
  (no Amplify SDK dependency) — see `web/src/auth.ts`.
- No Identity Pool — the SPA calls AWS only through API Gateway, never AWS services directly.

### Two application groups and the permission matrix

Exactly two User Pool groups are provisioned by the API stack (`cdk/lib/api-stack.ts`); there is no
admin UI, no self-signup, and no additional groups:

- **`GameCreators`** — create, abort, and delete games; also has read access.
- **`GameViewers`** — read-only access to games, replays, and scoreboards.

A user in **both** groups is treated as a creator. A user in **neither** group is denied
application access entirely (every route returns `403`). The matrix below is the single source of
truth; the server-side matrix lives in the `lib/api/authz.py` docstring and the SPA mirrors it in
`web/src/auth.ts` (`getUserRole`).

| Route | `GameCreators` | `GameViewers` | neither group |
| --- | --- | --- | --- |
| `GET /config` | read | read | `403` |
| `GET /games` | read | read | `403` |
| `GET /games/{id}` | read | read | `403` |
| `GET /games/{id}/frames` | read | read | `403` |
| `POST /games` | create | `403` | `403` |
| `POST /games/{id}/abort` | create | `403` | `403` |
| `DELETE /games/{id}` | create | `403` | `403` |

### The authN / authZ boundary (why some logic is "custom")

- **Authentication (authN)** is fully managed: the API Gateway Cognito User Pool authorizer
  verifies every Bearer token and rejects unauthenticated requests before they reach a Lambda.
  There is no custom code here.
- **Authorization (authZ)** — which group may do which action — is enforced in each handler via
  `lib/api/authz.py`. API Gateway's Cognito authorizer is all-or-nothing per route and cannot
  express this app's model (one pool, two roles, seven routes with different required roles), so
  the claim is read from `event["requestContext"]["authorizer"]["claims"]["cognito:groups"]` and a
  small, tested `require_role` helper makes the decision. This is the only custom authorization
  code.
- **The browser PKCE flow** in `web/src/auth.ts` is the client-side sign-in (token acquisition)
  against the Cognito Hosted UI; it is separate from and does not replace API Gateway authN.
  `getUserRole()` in the SPA reads the same `cognito:groups` claim to hide UI controls (New-game
  nav, Abort button) and render an access-denied state, but the API remains the authoritative check.

### Operator how-to (Cognito-only user and group administration)

All administration is done in the Cognito console (or CLI) — there is no in-app admin.

1. **Create a user** in the `GameCreators`/`GameViewers` User Pool (admin-created; set a temporary
   password or an invitation). There is no self-signup.
2. **Assign a group**: add the user to `GameCreators` (create + read) or `GameViewers` (read-only),
   or both (treated as a creator).
3. **Roll out an existing user**: to change someone's role, edit their group membership in the
   console. The change takes effect on the **next sign-in / token refresh** — the `cognito:groups`
   claim is stamped into the id token at auth time, so an already-signed-in browser keeps its old
   role until the user signs out and back in (or the token expires and is refreshed).
4. **Removing access**: remove the user from both groups and they are denied all routes (`403`)
   after their next sign-in.

Local development (`scripts/local_api_server.py`) has no authorizer and issues a fake creator
claim, so the full UI is available without Cognito.

## Cloudscape SPA (`web/`)

Three pages:

1. **New Game** — form mirroring `GameConfig`: a filterable per-power model picker grouped by
   provider (from `model-catalog.json`), a thinking selector for models with presets, a `timing`
   settings panel, a budget field, and the cost-estimate confirmation from the API. Only shows
   overrides the user actually sets; submits partial JSON to
   `POST /games`. Model changes reset thinking to the new model's default. Estimates use the default
   model profile and do not account for thinking-level changes. Presets added in #233 have not yet
   been live-validated.
2. **Replay** — message-by-message playback over `GET /games/{id}/frames`: play/pause/step/speed
   controls, a running log panel (messages, orders, resolutions, `NARRATION` frames in order), a
   `DEGRADED_EVENT` frame rendered as a visible badge/alert tied to the offending power, an Abort
   button while a game is `RUNNING`. Completed-game board states render both a structured per-phase
   supply-center table and an SVG map of unit positions and supply-center ownership.
   - **Turns navigator** (completed games): fills the collapsible left navigation panel (published
     by the page through `SplitPanelProvider`'s `navigationContent` slot; the panel only exists
     while a page publishes content and opens automatically on screens at least 1120px wide). The
     "New game" (creators only) and "Games" links live in the top bar next to "Sign out".
     Turns are grouped into collapsible years in a
     height-capped, scrolling list with previous/next turn buttons (Spring — Movement → Fall —
     Movement …) and previous/next tab buttons that step through the details tabs (Diaries,
     Narrator, Negotiations, Orders, Adjudication), running from a phase's last tab into the next
     phase's first. The arrow keys do the same (Up/Down turns, Left/Right tabs) unless focus is in a
     text field, tree, tab list or dialog. The selected turn's year stays open
     and the selected turn is scrolled into view; degraded, elimination and game-end markers show
     per turn and are summarized on collapsed years. The map and details (and the live view's board
     and activity) sit side by side on wide screens and stack full-width below Cloudscape's `xl`
     breakpoint, i.e. on tablets. The map is capped to the viewport height (`100dvh` less page chrome)
     and letterboxed rather than scrolled; in completed games the Map box collapses to its header,
     which gives the details the full width.
   - **Game configuration modal** (issue #119): a "Game configuration" button in the page header —
     available to both `GameCreators` and `GameViewers`, since it only reads the already-fetched
     `GET /games/{id}` detail (`resolvedConfig`) and never calls a creation endpoint — opens a
     read-only Cloudscape modal showing the game's **saved** configuration: map, per-power
     provider/model assignments (resolved through the model catalog into a human-readable
     "Display Name - Provider" label, falling back to the raw saved model id when the catalog has
     no metadata for it), selected thinking levels, any per-power prompt overrides, the timing settings, the spend budget,
     and the prompt version. When `resolvedConfig` is missing the modal shows an explicit
     "could not be loaded" state — it never substitutes the current defaults. Opening/closing the
     modal preserves playback state (position, speed, tab selection) and viewer-side game state.
   - **Power badge model tooltips** (issue #119, nice-to-have): `PowerBadge` accepts an optional
     `tooltip` prop and also reads one from `PowerModelProvider` context (wired up by
     `ScoreStatisticsPanel` from the game's `resolvedConfig.powers` + model catalog), exposed via
     `title` + `aria-label` + `tabIndex=0` so the tooltip is keyboard- and assistive-tech-accessible,
     not mouse-hover-only.
3. **Scoreboard** — per game (or aggregated across games by model): supply-center trajectory per
   power, and the compliance metric from `DEGRADED_EVENT` counts (illegal order / malformed output
   / timeout, broken out — throttling retries are explicitly excluded from this count).
   **Model call retries** are shown separately (Scoreboard page and the live/replay score
   panel's Retries tab), by model and by power, computed in the browser from the `tokenUsage` on
   outcome frames (`web/src/retryStatistics.ts`). A *request* is one agent turn; *retry calls* are
   its model calls beyond the first; the *retry rate* is requests needing at least one retry ÷
   requests. Retries are split into *content* (the harness re-asked after invalid or missing
   output) and *technical* (a call failed, e.g. timeout or throttling), and are operational
   telemetry, never compliance. Turns that exhausted their Step Functions retries are included
   as technical retries (see `data-model.md`). Frames without `failedCallCount` are excluded and shown as
   "Unavailable" for games recorded before this existed. The Scoreboard page keeps its existing
   5,000-frame read limit, so retry figures for very long games can be partial there.

**Deploying the built SPA:** Vite bakes `VITE_*` values into the bundle at build time, not runtime
— see `web/README.md` and the `make web.env`/`deploy.web` Makefile targets, which regenerate
`web/.env.production.local` from the deployed `AiDiplomacy-Api-<stage>` stack's `CfnOutput`s before
every build.

### Custom domain (SPA)

The Web stack can optionally configure a CloudFront alias + Route53 records using an existing
hosted zone. The stack creates and DNS-validates the ACM certificate in `us-east-1` (required by
CloudFront) against that zone. Provide a single CDK context value:

- `webDomainName` — the registered domain name whose Route 53 hosted zone already exists
  (for example `example.com`). The SPA is served from `diplomacy-<namespace>.<domain>`.
  `HostedZone.fromLookup` resolves the zone by name at synth time.

If omitted, the deployment keeps the default CloudFront distribution domain.
