# AI Diplomacy — Web SPA

Cloudscape SPA over the API Gateway + Cognito backend described in
`docs/architecture/api-and-web.md`:
New Game, Games (list), Replay (frame-by-frame playback + abort), Scoreboard.

## Live replay

Running games show the latest authoritative board and phase-grouped Activity in
separate cards (a 4 + 8 column split). The map fills its card; narration appears
only in each phase's Narrator tab, including narrator degradation notices.
Expanding an earlier phase updates Score and Statistics using that phase's
frames and cumulative history through its last frame. If it has no board yet,
the score uses the last authoritative board available at that point. The map
and season header continue following live activity; **Follow live** returns
the activity selection and statistics to the newest phase.

Live updates allow only one poll at a time and merge frames by their sequence ID,
so slow or repeated responses cannot duplicate diary entries or inflate statistics.
Responses from a paused or closed view are ignored. Poll failures are displayed
and retried on the next polling interval.

The read-only season steps mark the current stage and completed predecessors.
Opening board snapshots do not end negotiation; submitted orders or resolutions
advance movement seasons to Orders, followed by Retreats when applicable.
Winter shows Adjustments. Cloudscape Steps uses per-step statuses, not an
`activeStepIndex` prop.

## Local development

1. Deploy `AiDiplomacy-Api-<stage>` and `AiDiplomacy-Web-<stage>` (`cd ../cdk && npx cdk deploy
   AiDiplomacy-Api-dev AiDiplomacy-Web-dev`), then read the `ApiUrl`, `UserPoolClientId`, and
   `UserPoolDomainUrl` CfnOutputs.
2. Copy `.env.example` to `.env.local` and fill in those values.
3. Create at least one Cognito user (admin-created only, no self-signup):
   `aws cognito-idp admin-create-user --user-pool-id <UserPoolId> --username <email> ...`.
4. `npm install && npm run dev`.

### Testing without Cognito/API Gateway

`Data`, `Engine`, `Agent`, and `Orchestration` still need to be deployed for the target stage, but
`Api`/`Web`/Cognito do not. Run the handlers directly over plain HTTP instead, in one terminal:

```sh
npm run dev:local-api   # python -m scripts.local_api_server --stage dev, on http://localhost:8000
```

and Vite in another:

```sh
npm run dev:local       # vite with VITE_API_BASE_URL=http://localhost:8000
```

No `.env.local` needed for this path — leaving `VITE_COGNITO_*` unset makes `src/auth.ts` skip the
Hosted UI redirect entirely, and `local_api_server.py` injects a fake authenticated user in place
of the Cognito authorizer. Pass `--stage <namespace>` to `dev:local-api` via
`npm run dev:local-api -- --stage prod` if targeting another namespace instead.

## Deploying the built SPA

`make deploy.web namespace=<stage>` (from the repo root) regenerates `web/.env.production.local`
from the deployed `AiDiplomacy-Api-<stage>` stack's `ApiUrl`/`UserPoolClientId`/`UserPoolDomainUrl`
outputs, runs `npm run build`, syncs `dist/` to the `AiDiplomacy-Web-<stage>` stack's S3 bucket, and
invalidates the CloudFront distribution. Vite bakes `VITE_*` values into the build at build time,
not runtime, so this env file must exist *before* `npm run build` runs — `make build.web`/
`deploy.web` handle that automatically; a manual `npm run build` in `web/` will not.

For a custom SPA domain, deploy CDK with:
`-c webDomainName=<domain>` (the registered domain whose Route 53 hosted zone already exists;
the SPA is served from `diplomacy-<namespace>.<domain>`).
