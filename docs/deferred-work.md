# Deferred / Known Gaps

Explicitly out of scope for now, not oversights. New work items should become GitHub issues rather
than entries here; this list is a snapshot carried over from the original planning document.

- Live/streaming replay of an in-progress game (AppSync/WebSocket) — replay is post-hoc only.
- "Alliance durability"/"betrayal" metrics — the scoreboard is win progress + rules-compliance
  only.
- Multiple map variants beyond `standard`.
- Cross-account/multi-tenant concerns — single-account internal demo.
- AgentCore Gateway and Identity — Harness + Memory and the inline intent tools
  (`send_message`/`submit_orders`/`end_negotiation`/`diary_entry`) are the current requirements.
  Add Gateway when an agent-initiated, read-only `get_inbox` refresh or similar safely-scoped
  service tool becomes necessary.
- Chained per-phase Step Functions executions — see
  [architecture/orchestration.md](architecture/orchestration.md#recorded-decision-chained-per-phase-executions-not-yet-implemented).
- React Testing Library tests for the SPA — not yet implemented (see #13); a Playwright/Cypress
  pass against a real dev stage is a further stretch goal.
- CDK Pipelines-based deploy automation (`cdk/lib/pipeline-stack.ts`) — deploys are currently
  manual, human-triggered `make deploy`/`make deploy.web` runs; see
  [development.md](development.md#local-vs-deploy).
