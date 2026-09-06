# Deferred / Known Gaps

Explicitly out of scope for now, not oversights. New work items should become GitHub issues rather
than entries here; this list is a snapshot carried over from the original planning document.

- Graphical map rendering in Replay (structured table view ships; SVG/graphic map is a stretch
  goal).
- Live/streaming replay of an in-progress game (AppSync/WebSocket) — replay is post-hoc only.
- "Alliance durability"/"betrayal" metrics — the scoreboard is win progress + rules-compliance
  only.
- Prompt caching optimization — apply once cost/latency is measured, not upfront.
- Multiple map variants beyond `standard`.
- Cross-account/multi-tenant concerns — single-account internal demo.
- **Data retention/TTL on `Games` and `Frames` items** — no cleanup mechanism ships yet; revisit
  with a DynamoDB native TTL attribute once retention becomes a real concern.
- AgentCore Gateway and Identity — Harness + Memory and the inline intent tools
  (`send_message`/`submit_orders`/`end_negotiation`/`diary_entry`) are the current requirements.
  Add Gateway when an agent-initiated, read-only `get_inbox` refresh or similar safely-scoped
  service tool becomes necessary.
- **Per-round message cap not surfaced to the model** — `lib/orchestration/negotiation_writer.py`
  hard-rejects (fallback `SKIP`) any negotiation turn where a power's `send_message` calls exceed
  `maxMessagesPerAgentPerRound`, but the harness prompt doesn't tell the model that limit. Observed
  live: 5 of 7 powers exceeded a `maxMessagesPerAgentPerRound: 2` cap and were skipped as
  `MALFORMED_OUTPUT` degraded events.
- **`cdk deploy`/`cdk synth` always builds every namespace stage's stacks, even for a single-stack
  target** — combined with `bundlePythonDependencies` defaulting to `true`, every deploy
  Docker-bundles every Python Lambda layer, dominating synth time. Needs a deploy-time flag to
  scope synthesis to the requested namespace, and/or a fast-iteration flag to skip Docker bundling
  outside of real deploys.
- Chained per-phase Step Functions executions — see
  [architecture/orchestration.md](architecture/orchestration.md#recorded-decision-chained-per-phase-executions-not-yet-implemented).
- Mantle model support — add only when the AWS SDK publishes a compatible service model, after
  per-model forced-tool-use conformance tests pass.
- Custom domain for the SPA/API (Route53 + ACM) — see
  [architecture/api-and-web.md](architecture/api-and-web.md#custom-domain-deferred).
- React Testing Library tests for the SPA — not yet implemented; a Playwright/Cypress pass against
  a real dev stage is a further stretch goal.
- JS bundle code-splitting for the web SPA (currently a single >1MB chunk).
- Retreats/builds-phase narration — only movement-phase narration is implemented.
- CDK Pipelines-based deploy automation (`cdk/lib/pipeline-stack.ts`) — deploys are currently
  manual, human-triggered `make deploy`/`make deploy.web` runs; see
  [development.md](development.md#local-vs-deploy).
