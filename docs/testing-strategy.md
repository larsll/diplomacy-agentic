# Testing Strategy

Layered pyramid, heaviest at the bottom. The system deliberately separates deterministic logic
(engine, config, prompt assembly, orchestration control-flow) from the parts that call live models
— the former is fully testable without AWS credentials or spend, and should be the bulk of the
suite.

**Level 0 — pure logic, fully local, no AWS, no Docker. Run on every commit / pre-commit.**
- `engine/tests/test_datc_cases.py` — DATC test cases (convoy paradox, support cut, retreats, etc.)
  as fixed input→expected-output pairs against the `pydip` wrapper. The single most important suite
  in the repo — the game's ground truth.
- `engine/tests/test_map_render.py` — snapshot tests for `render_static_map`/`render_dynamic_state`
  against stored fixtures.
- `lib/config/tests/test_config_merge.py` — partial `GameConfig` overrides (valid, invalid, edge
  cases) against the deep-merge + JSON Schema validation logic.
- `lib/orchestration/jsonata/` + tests — every Choice/Map condition extracted as a standalone
  string and tested against sample `$states.input` shapes directly, before embedding in the ASL.

**Level 1 — AWS-shaped but mocked/local. Run on every commit.**
- `lib/api/tests/` — `moto` for a fully in-memory DynamoDB; real `boto3` calls in the handlers, no
  network, no cost.
- `cdk/test/` — `aws-cdk-lib/assertions` (`Template.fromStack(...)`) against synthesized
  CloudFormation: table key schemas, IAM least-privilege, presence of `Catch` blocks on Task
  states. Runs as part of `cdk synth`, catches infra regressions before any real deploy.
- Step Functions Local / moto-backed orchestration flow tests — needs Docker, not AWS credentials.

**Level 2 — AgentCore Harness and Memory, deterministic where possible. Run on every commit.**
- `lib/agents/tests/fixtures/` — Harness request/response fixtures for successful tool calls,
  malformed tool calls, timeouts, and private-memory isolation.
- `lib/agents/tests/test_adapters.py` — validates the reusable prompt/tool contract.

**Level 3 — live smoke test. NOT run on every commit — manual or scheduled only.**
- `scripts/run_smoke_game.py` — one real deployed execution against a dev/sandbox stage: cheapest
  catalog models, `maxNegotiationRounds: 1`, a small `maxSpendUsd` cap. Asserts the resulting
  `Frames` sequence is structurally sane end-to-end. Costs real money.

**Level 4 — provider conformance canary. Scheduled, not per-commit.**
- A small job sending one fixed prompt to every model in `model-catalog.json`, asserting the tool
  call still parses. Catches a provider silently changing tool-call format — a canary, not a
  deployment gate.
- External providers (`ollama-cloud`, `huggingface`) are verified per catalog entry with
  `scripts/check_model_catalog.py --models <provider>/<modelId>` against a deployed stage and a
  real key; see [development.md](development.md#external-model-providers). Offline tests
  (credentials, redirect safety, auth retry, stop-reason mapping, no-secret-leak) use mocked
  transports and run in Levels 0–1.

**UI:**
- `web/src/components/replayMapSvg.test.ts` — Vitest visual-regression tests for Replay map
  rendering: the rendered SVG is rasterized to PNG (`@resvg/resvg-js`) and pixel-diffed
  (`pixelmatch`) against checked-in PNG snapshots. Regenerate with `UPDATE_SNAPSHOTS=1 npm test`.
  It also covers the order-arrow overlay; `replayMapOrders.test.ts` covers which orders the
  Orders (all submitted) and Adjudication (only successful) tabs draw.
- Broader React Testing Library coverage against Cloudscape components with mocked API responses is
  still not implemented.

**In CI, practically:** a fast job (Levels 0–2, every push, no real AWS credentials needed) and a
slow/manual one (Levels 3–4, needs real credentials and budget).

Run locally: `PYTHONPATH=lib pytest engine/ lib/agents/ lib/api/ lib/config/
lib/orchestration/` (or `make test.python`), `cd cdk && npm test` (or `make test.cdk`). See
[AGENTS.md](../AGENTS.md) for the exact commands.
