# API, Auth, and Web SPA

## API layer

- `POST /games` (`lib/api/create_game.py`): fetch default config from SSM, deep-merge with the
  partial `GameConfig` body, validate against `game-config.schema.json`, run a pre-flight cost
  estimate (below), write the `Games` META item, `StartExecution` on the state machine with the
  resolved config as input, return `gameId`.
- `GET /games/{gameId}`: return the META item (status, resolved config, spend so far).
- `GET /games/{gameId}/frames?cursor=...`: paginated frame reader, used by the replay viewer.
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

**Pre-flight cost estimate** (in `create_game`, before `StartExecution`): using the resolved
`GameConfig`'s power roster and timing settings, plus rough token estimates per phase and the
static pricing table, compute an estimated cost range. If `budget.maxSpendUsd` is unrealistically
low (would almost certainly hit `BUDGET_STOPPED` immediately) or suspiciously high relative to
expected cost, the response includes a warning rather than silently proceeding.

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

1. **New Game** — form mirroring `GameConfig`: a per-power provider/model picker (from
   `model-catalog.json`), a `timing` settings panel, a budget field, and the cost-estimate
   confirmation from the API. Only shows overrides the user actually sets; submits partial JSON to
   `POST /games`.
2. **Replay** — message-by-message playback over `GET /games/{id}/frames`: play/pause/step/speed
   controls, a running log panel (messages, orders, resolutions, `NARRATION` frames in order), a
   `DEGRADED_EVENT` frame rendered as a visible badge/alert tied to the offending power, an Abort
   button while a game is `RUNNING`. Completed-game board states render both a structured per-phase
   supply-center table and an SVG map of unit positions and supply-center ownership.
   - **Game configuration modal** (issue #119): a "Game configuration" button in the page header —
     available to both `GameCreators` and `GameViewers`, since it only reads the already-fetched
     `GET /games/{id}` detail (`resolvedConfig`) and never calls a creation endpoint — opens a
     read-only Cloudscape modal showing the game's **saved** configuration: map, per-power
     provider/model assignments (resolved through the model catalog into a human-readable
     "Display Name - Provider" label, falling back to the raw saved model id when the catalog has
     no metadata for it), any per-power prompt overrides, the timing settings, the spend budget,
     and the prompt version. When `resolvedConfig` is missing the modal shows an explicit
     "could not be loaded" state — it never substitutes the current defaults. Opening/closing the
     modal preserves playback state (position, speed, tab selection) and viewer-side game state.
   - **Power badge model tooltips** (issue #119, nice-to-have): `PowerBadge` accepts an optional
     `tooltip` prop and also reads one from `PowerModelProvider` context (wired up by
     `ScoreStatisticsPanel` from the game's `resolvedConfig.powers` + model catalog), exposed via
     `title` + `aria-label` + `tabIndex=0` so the tooltip is keyboard- and assistive-tech-accessible,
     not mouse-hover-only.
3. **Scoreboard** — per game: supply-center trajectory per
   power, and the compliance metric from `DEGRADED_EVENT` counts (illegal order / malformed output
   / timeout, broken out — throttling retries are explicitly excluded from this count).
   Model retry frequency is shown separately, grouped by the **observed model ID**, with
   per-power attribution. A **By model / By power** segmented selector switches a single table,
   keeping the same metric columns in both views. Replay's shared live/completed Score and Statistics panel exposes the
   same counters in its **Retries** tab, accumulated up to the selected phase.

### Retry frequency (issue #120)

`MODEL_ATTEMPT` frames carry `requestId`, `invocationId`, `modelId`, `power`, and `stage`.
They measure observed Runtime model calls, independently of whether the logical request
eventually succeeds or produces a degraded fallback. They do not change game scores,
compliance/degradation counts, retry limits, timeouts, fallback decisions, or adjudication.

For each model (and separately each power/model):

- **Original requests**: distinct measured logical request IDs with at least one observed attempt.
- **Additional retry calls**: distinct invocation IDs beyond the first in each logical request.
  An initial call is never a retry. Three calls for one request contribute two retries.
- **Requests requiring retry**: logical requests with at least two distinct observed attempts.
  Three calls for one request contribute **two additional retry calls**, but only **one
  request requiring retry**: one measures overhead, the other how often requests need help.
- **Request retry rate**: `100 × requests requiring retry / original requests`, **not**
  retries divided by calls. A failure without an additional invocation contributes no retry.
- **Content / Technical / Unknown retry calls**: a breakdown of additional retry calls by
  the structured failure that triggered each call, not the request's final outcome.
  Content covers illegal orders, malformed/missing required tool output, and context overflow; technical covers
  timeout, throttling, service, and transport failures. Unknown includes older attempts without
  reason telemetry. These three counts sum to additional retry calls and are shown in both views.
  Technical calls are not counted as content failures or compliance penalties.

The shared aggregation deduplicates invocation IDs, so replayed bookkeeping never adds calls.
Multiple powers using one model share a model row but retain separate power rows. The
aggregator also accepts combined game frames (request IDs include the game identity); there
is currently no separate cross-game model-statistics page. Historical games/powers with no
attempt telemetry display **Unavailable**, not zero. Unmeasured history contributes neither
requests nor retries to rates; partially instrumented games describe only observed requests.

Measurement boundaries and deferred coverage are described in
[agents-and-prompts.md](agents-and-prompts.md#retry-measurement-boundary).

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
