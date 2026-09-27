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
- All routes sit behind a Cognito User Pool authorizer.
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
3. **Scoreboard** — per game (or aggregated across games by model): supply-center trajectory per
   power, and the compliance metric from `DEGRADED_EVENT` counts (illegal order / malformed output
   / timeout, broken out — throttling retries are explicitly excluded from this count).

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
