# Progress

Append concise session notes here. Record decisions, validation evidence, blockers, and the next concrete step; do not duplicate issue checklists. Compressed periodically — older entries are folded into one-line summaries once superseded or fully validated; see `git log`/`git show <sha>:PROGRESS.md` for full historical detail if needed.

## Milestone history (compressed)

- **2026-09-05**: Fixed the mypy failure caused by generated CDK `asset.*` files in `cdk/cdk.out/`; excluded that synth output from the Python type scan so `mypy .` checks only source files. Validation: `pytest -q` passes (309 tests); `mypy .` passes after the exclusion.
- **2026-09-06**: `make deploy.web` failed with `AccessDenied` on `s3:ListBucket` (site bucket) and
  `cloudfront:CreateInvalidation` under the `AiDiplomacy-AgenticDeveloper` sandbox role — expected,
  since that role was scoped only for `cdk deploy`/diagnostics, not the web SPA's own bucket/
  distribution. Added `WebSiteBucketAccess` (name-scoped, `aidiplomacy-web-*-sitebucket*`) and
  `WebDistributionInvalidation` (tag-scoped, `Application=ai-diplomacy`) statements to
  `docs/iam/agentic-developer-policy.json`; documented in `docs/iam/README.md`. Needs a manual
  re-run of `docs/iam/setup-agentic-developer.sh` by the user (IAM changes are never applied by
  the agent itself) before `make deploy.web` will work under that role.
- **2026-09-06**: `make deploy`/`make destroy` (`cdk deploy --all`/`cdk destroy --all`) failed with
  `"No stack found in the main cloud assembly."` because this app's stacks are nested inside a
  `Stage` (`AiDiplomacyStage`), not directly under the `App`, and `--all` only matches direct-child
  stacks (confirmed on aws-cdk 2.1139.0). `cdk synth` has no `--all` flag at all — it always
  synths every stack by default. Fixed `deploy.cdk`/`destroy` in the Makefile to pass the quoted
  glob `'$(namespace)/*'` as the stack selector instead of `--all`; verified via `make -n
  deploy.cdk namespace=dev` → `cdk deploy 'dev/*' -c namespace=dev`, and a real `cdk deploy 'dev/*'
  --no-execute` run against the `Api` stack produced a changeset with no errors. Note: an earlier
  `cdk deploy -c namespace=dev --all` attempt during this investigation did create a real (unexecuted,
  `--no-execute`) CloudFormation changeset on `AiDiplomacy-Api-dev` before the bug was understood —
  left in place (harmless, never applied) rather than risk further mutating commands.
- **2026-09-06**: `cdk synth`/`list`/`deploy` were slow; root-caused two stale-cache issues rather
  than a code bug: (1) a bloated local `cdk/cdk.out/` (grown over many manual synths, holding
  every historical asset-staging dir) — `rm -rf cdk/cdk.out` alone made `make synth` fast again;
  (2) the CDK CLI's toolkit-lib creates a private synth output per invocation under
  `/tmp/cdk.out<random>` (`ExecutionEnvironment.create` in `node_modules/aws-cdk/lib/index.js`)
  whenever no explicit `outdir` is passed, and only deletes it on a *successful* run — interrupted
  runs (Ctrl-C, killed terminals) orphan it. Found 144 leftover dirs / ~14G in `/tmp`; `rm -rf
  /tmp/cdk.out*` is safe (same recurring issue as the `/tmp` `ENOSPC` incident logged below on
  fixing the AgentCore Harness Lambda). No code changes were required for either fix; both are
  environment cache cleanup, worth repeating if synth/deploy slows down again.
- **2026-09-06**: Moved `agents/`, `api/`, `config/`, `orchestration/` under a new `lib/` directory
  (`lib/agents/`, etc.); `engine/` and `scripts/` stay at the repo root. Import statements are
  unchanged (`from agents.x import y` still resolves) via `pythonpath = ["lib", "."]`
  (pyproject.toml) and `export PYTHONPATH := lib` (Makefile). `orchestration-stack.ts`/
  `api-stack.ts`'s `lambda.Code.fromAsset`/`PythonLayerVersion` now point at `lib/` instead of the
  repo root, so the Lambda asset fingerprint/zip only ever contains the 58 files (700K) actually
  needed, instead of walking the whole repo behind an exclude list that had to chase every
  dev-tool cache dir (`.mypy_cache`, `.ruff_cache`, etc.) by hand. `REPO_CODE_ASSET_EXCLUDES`
  (stage-stack.ts) shrank accordingly. Also fixed `agent-stack.ts`'s direct `readFileSync`/
  `execFileSync` references to `config/`/`agents/` JSON+prompt files to the new `lib/` paths.
  `.github/workflows/ci.yml`'s `pytest engine/ agents/ api/ config/ orchestration/` line was
  intentionally NOT touched (workflow changes need explicit human approval) — needs a manual
  one-line update to `pytest engine/ lib/agents/ lib/api/ lib/config/ lib/orchestration/` (with
  `PYTHONPATH=lib` set) before CI will pass again.
  Validation: `make test.python test.scripts` (325 + 17 passed), `make test.cdk` (16/16),
  `make lint.python` (added `src = [".", "lib"]` to `[tool.ruff]` so isort still recognizes
  `agents`/`api`/`config`/`orchestration` as first-party from their new location), `make
  typecheck.python` (added `mypy_path = ["lib"]`), `npm run format:check` in `cdk/` all pass.
- **2026-09-06**: Replaced the fixed `dev`/`demo` `stageName` union with an arbitrary `namespace`
  string (required CDK context `-c namespace=<name>`, validated: lowercase alphanumeric/hyphen,
  1-8 chars) across all six stage-aware stacks, so ad-hoc deployments (e.g. `-c namespace=alice`)
  no longer require code changes. Decoupled retention behavior from the namespace value into its
  own `-c retain=true` context flag (`StageStack.retain`); `RemovalPolicy.RETAIN`/
  `autoDeleteObjects` in `web-stack.ts`/`api-stack.ts` now key off `retain`, not
  `namespace === "demo"`. `cdk.json` sets `namespace: "dev"` as the local default so
  `npx cdk synth`/existing `AiDiplomacy-*-dev` stack-name selectors in docs keep working
  unchanged; `demo` (or any other namespace) requires an explicit `-c namespace=` override, and
  `bin/ai-diplomacy.ts` now deploys a single `AiDiplomacyStage` (no more implicit dual dev+demo
  synth). Validation: `cd cdk && npm test` (14/16 pass; the 2 pre-existing ITALY-model-assignment
  failures reproduce identically on `main`, confirmed via `git stash`), `npx tsc --noEmit`, and
  manual `npx cdk synth` runs with the default, an invalid (`Bad_Name`), and an empty namespace.
- **Milestone 0** (2026-08-26): Agent workflow setup (`AGENTS.md`/`CLAUDE.md`, code-review checklist, `.venv`/Python 3.14 convention).
- **Milestone 1**: Forked/ported `taparkins/pydip` into `engine/vendor/pydip/` (MIT, 202 inherited tests pass on 3.14); added `engine/adjudicator.py` (JSON-facing wrapper, pydip authoritative) and `engine/map_render.py`; packaged as a container-image Lambda.
- **Milestone 2**: CDK skeleton — six empty stage-aware stacks (`dev`/`demo`), CDK/Jest/ESLint/Prettier/cdk-nag tooling.
- **Milestone 3**: Data layer — `Games`/`Frames` on-demand DynamoDB tables, SSM default config, `model-catalog.json`, JSON Schema validation, `create_game` Lambda (merge/validate/pre-flight cost estimate/`StartExecution`).
- **Milestone 4**: Standard Bedrock Converse adapter (forced `toolChoice`, malformed-output detection); Bedrock Mantle explicitly deferred (no compatible `boto3` service model at the time).
- **Milestone 5**: Deterministic prompt assembly — shared rules layer + neutral per-power persona + dynamic user-turn context; per-power `promptOverride` appends only.
- **Milestone 6**: Full season loop — negotiation rounds → orders → adjudication → retreats → builds → diary → narrator → win-condition/elimination check → loop or `GAME_END`. Built incrementally with many live-smoke-test-discovered bugs fixed along the way (see "Notable bugs found via live smoke testing" below). Architecture pivoted early in this milestone from a direct `bedrock-runtime` adapter to **AgentCore Harness + private Memory** as the actual MVP execution layer (`agents/adapter_bedrock_runtime.py`/`_converse.py`/`handler.py` kept only as reference/test code, confirmed dead on the real invocation path). Seven per-power Harnesses + one narrator Harness, dynamic `actorId`/`sessionId` for per-game/per-power memory isolation.
- **Milestones 7–8**: Cognito User Pool + API Gateway (`api/create_game.py`, `get_game.py`, `list_games.py`, `get_frames.py`, `abort_game.py`, `get_config.py`) and the Cloudscape SPA (`web/`: New Game, Games List, Replay with playback controls, Scoreboard) — hand-rolled Cognito Hosted UI OAuth2 PKCE client (no Amplify). `scripts/local_api_server.py` added to test the API/SPA without Cognito/API Gateway.
- **Deployment status**: `dev/Data`, `dev/Engine`, `dev/Agent`, `dev/Orchestration` deployed and live-smoke-tested repeatedly. `dev/Api`/`dev/Web` (Cognito/API Gateway/CloudFront) built and locally validated but **not yet deployed** — pending explicit approval, since Cognito user creation is a manual step. No `demo` stage work has started.
- **Not yet done / explicitly deferred** (see `PLAN.md` §12 for the full list): spend/budget-stop tracking, Bedrock Guardrails (§5.1), graphical map rendering, custom domain (§10.1), data retention/TTL, `negotiateOnRetreatsAndBuilds=true` behavior, React Testing Library tests for the SPA, JS bundle code-splitting, retreats/builds-phase narration (only movement-phase narration is implemented).

### Notable bugs found via live smoke testing (all fixed, kept for the debugging patterns)

- **Step Functions double-wrap footgun**: a `Pass` state using `parameters: {"x.$": ...}` + `resultPath: "$.x"` wraps the result in an extra `{"x": ...}` layer instead of overwriting in place. Hit this twice independently (`ExtractOrders` orders array, `IncrementOrderAttempt` counter) — both silently broke retry/validation logic without failing synth, jest, or even a `SUCCEEDED` smoke test. Only comparing degraded-event counts or execution-history state-entry counts revealed it. Fix pattern: use a nested field (`attemptState.attempt`) always read/written through the same dotted path, or `inputPath` with no `parameters` to copy a value directly.
- **`numberLessThanJsonPath` vs `numberLessThanEqualsJsonPath`** off-by-one under-delivered one retry attempt; `orderRetryLimit` now means "number of retries," not "highest attempt index allowed."
- **Cross-region Bedrock inference profiles** (`global.`/`us.`/`eu.`/`apac.` prefixes) can invoke the underlying foundation model in *any* region within that geography, not just the stack's own region — IAM must wildcard the `foundation-model` resource region for every cross-region prefix, not just `global.`.
- **CDK `Tags.of(app)` does not propagate across `Stage` boundaries** — resources inside a `Stage` construct need their own `Tags.of(this).add(...)` inside the stage constructor, or tag-conditioned IAM policies silently 403.
- **Lambda's implicit auto-created log groups never get the stack's tags** — give every Lambda an explicit CDK-managed `logs.LogGroup` so tag-conditioned IAM log-read policies actually apply to it.
- **`logs:DescribeLogGroups`/`DescribeLogStreams` are list-type actions that AWS does not support scoping by resource tag/ARN** — even with an explicit `logs.LogGroup` correctly tagged, a tag-conditioned policy statement still 403s on `Describe*`. Fixed (2026-08-29) by splitting `docs/iam/agentic-developer-policy.json` into an unconditioned `Resource: "*"` statement for `Describe*`/list actions (metadata/names only) and a separate tag-conditioned statement for actual content reads (`GetLogEvents`/`FilterLogEvents`/etc.) — re-run `docs/iam/setup-agentic-developer.sh` with elevated credentials to apply.
- **Different models fail differently under forced tool-use**: Claude Haiku 4.5 tends to *forget to call the tool at all* (protocol compliance, doesn't respond well to more specific rejection reasons since there's no prior rejection to react to); Amazon Nova Pro reliably calls the tool but more often submits *factually wrong* arguments (stale board state, coast-suffix confusion, occupancy violations — *does* respond well to specific `IllegalOrderError` messages fed back via `retryReason`).
- **Overloading one tool name across two phase-specific meanings confuses models**: the original design where `submit_orders` meant "readiness" during negotiation and "real orders" during the orders phase reliably caused models to believe they'd already submitted real orders (skipping the real call later, hitting fallback-to-HOLD) and/or all powers spuriously signaling readiness in round 1 (killing negotiation). Fixed by giving the phase-specific signal its own distinct no-op tool name (`end_negotiation`), same pattern already used for `diary_entry`. **`InvokeHarness`'s `allowedTools` per-call restriction param is NOT a viable alternative** — see `PLAN.md` §6 for the "tried it, broke 100% of tool calls" writeup (2026-08-29); distinct tool names + prompt text is the only pattern that's actually worked.
- **A tool with empty `inputSchema.properties` (e.g. `end_negotiation`) breaks streamed no-argument tool calls**: Bedrock's `contentBlockDelta` never fires for that content block, so the accumulated `input` stays `""` and `json.loads("")` raises `JSONDecodeError`. Fix: `json.loads(tool_call["input"] or "{}")`.

## Recent sessions (full detail)

### 2026-09-05 — Investigated ENGLAND's Spring 1901 "state mismatch" confusion (game
`78d75d21-9c68-4d4e-8600-3a1a4c9b6c3b`); added engine-computed per-order results

- Root-caused via `python -m scripts.report_game --stage dev --game-id 78d75d21-...`: England
  ordered both fleets (`Edinburgh Coast`, `London Coast`) to `North Sea` with no support
  differential, so `pydip` correctly bounced both (self-bounce) — the resolved game state the
  model saw was accurate; the model just didn't recognize a self-inflicted two-unit bounce and
  wrote a confused diary entry second-guessing the engine. Not a code bug.
- Added a short clarification to `agents/prompts/rules_layer.md` explaining that an un-moved unit
  in the resolved state means a bounce (often self-inflicted), not an engine error.
- Since the model had no explicit signal beyond raw unit positions, added real per-order
  adjudication results end-to-end: `engine/adjudicator.py`'s `adjudicate_movement`/
  `adjudicate_retreats`/`adjudicate_adjustments` now each return an `orderOutcomes` list (one
  entry per submitted order, with a `result` string: `succeeded`/`bounced, holds at <X>`/
  `dislodged (retreat to: ...)`/`held`/`disbanded`/`failed, no unit built`), derived the same way
  `scripts/report_game.py`'s pre-existing `_order_outcome` CLI helper already did (compare
  pre/post unit sets + dislodged list) — pydip itself has no public per-order result API, only an
  internal resolution map. `orderOutcomes` persists as part of serialized game state (same
  pattern as `dislodged`) so it's safe for `_reconstruct_position` (ignores unknown keys) and
  naturally flows into every subsequent context dump without new Step Functions wiring.
  `agents/harness_bridge.py` renders it as an explicit "Results of the previous phase's orders
  (authoritative - do not second-guess)" text block in the orders/retreats/builds/diary/round-1
  negotiation contexts. `cdk/lib/orchestration-stack.ts`'s three `RESOLUTION` frames and the
  narrator's `resolution` input now source from `$.gameState.orderOutcomes` (the real adjudicated
  outcome) instead of `$.orderResults`/`$.retreatResults`/`$.buildResults` (the raw submitted
  orders, which is all those frames carried before). `web/src/pages/Replay.tsx`'s `RESOLUTION`
  case (previously `return null`, i.e. never rendered) now lists each order's outcome in the
  Adjudication tab. Validation: `pytest engine/ agents/ orchestration/ scripts/ -q` (315 passed,
  added targeted `orderOutcomes` assertions to `engine/tests/test_adjudicator.py`); `npx jest`
  in `cdk/` (16 passed, updated two ASL-fragment regexes in `application-stage.test.ts` for the
  new `gameState.orderOutcomes` payload path); `npx tsc --noEmit` in `web/` clean. Not yet
  deployed/live-tested.

### 2026-09-04 — Fixed three live build-phase bugs: missing CDK payload wiring, missing success toolResult, stale supply-center ownership timing

- **Bug 1 (missed builds, multiple powers):** `cdk/lib/orchestration-stack.ts`'s `BuildTurns` Map
  `itemSelector` computed `requiredCount`/`availableBuildLocations` correctly from
  `engine/adjudicator.py`'s `select_adjustment_powers`, but the following `InvokeBuildTurn`
  `LambdaInvoke`'s `payload` never re-listed those two fields, so `agents/harness_bridge.py`'s
  `builds_turn_handler` always received `None` for both (no error — `event.get(...)` just returns
  `None`). Diagnosed via direct DynamoDB frame inspection of game `61a076bd-...`: Turkey's build
  succeeded, five other powers submitted empty Winter 1901 orders, and zero `DEGRADED_EVENT`
  frames existed (ruling out validation-retry failure). Fix: added the two missing fields to
  `InvokeBuildTurn`'s payload. Deployed to `dev/Orchestration`.
- **Bug 2 (no success confirmation to the model):** `negotiation_turn_handler`/`orders_turn_handler`/
  `retreats_turn_handler`/`builds_turn_handler` in `agents/harness_bridge.py` only sent a
  `toolResult` back to the Harness on the error/retry path; on success they wrote the frame and
  returned immediately, leaving the model's own session memory without confirmation that its
  submission succeeded. Added `_send_confirmation`/`_uniform_success_results` helpers that replay
  one more fire-and-forget `toolResult` turn (status `"success"`) after persisting each turn's
  frame, wrapped in `contextlib.suppress(AgentTimeoutError, AgentMalformedOutputError)`. Added
  regression tests for all four handlers' success paths in
  [agents/tests/test_adapters.py](agents/tests/test_adapters.py). Deployed to `dev/Agent`.
- **Bug 3 (stale supply-center ownership at Fall's end):** After deploying bug 1/2's fixes, a new
  game (`1c370ba2-...`) still showed England alone forfeiting a legitimate build. Root cause:
  `state["supplyCenters"]` was only recomputed inside `adjudicate_adjustments`, at the very end of
  the builds phase — but `select_adjustment_powers`/`calculate_adjustment_counts` (used to compute
  `requiredCount`) derive ownership from pydip's occupation-based `calculate_adjustments`, which
  correctly recognized England's fleet had captured Norway in Fall movement. So the model was told
  "you have 1 build" while the same prompt's embedded `gameState` JSON still showed England's old,
  pre-capture supply-center count — a direct contradiction that likely caused it to distrust the
  notice and submit empty orders. Fix: `adjudicate_movement`/`adjudicate_retreats` in
  `engine/adjudicator.py` now call a new `_recompute_supply_centers` helper (same pydip logic)
  whenever their result phase is `*-WINTER-ADJUSTMENT`, so ownership is correct as soon as the
  state exists rather than one phase later. Added two regression tests (captured-via-movement and
  captured-via-retreat) in [engine/tests/test_adjudicator.py](engine/tests/test_adjudicator.py).
  Deployed to `dev/Engine`.
- **Follow-up UI bug:** `web/src/pages/Replay.tsx`'s `ORDER_SUBMITTED` frame renderer didn't
  include `unitType` for `BUILD` orders (showed "BUILD London Coast" instead of "BUILD ARMY London
  Coast"), unlike `scripts/watch_game.py`/`report_game.py` which already rendered it correctly.
  Added a shared `formatOrder` helper to fix.
- Validation: `pytest engine/ agents/ api/ config/ orchestration/ scripts/ -q` → 326 passed;
  `cd cdk && npm test -- --runInBand` → 16/16 passed; `ruff check` clean;
  `npx eslint`/`npx tsc --noEmit` clean on the modified web file.

### 2026-09-04 — Final CDK validation: direct per-phase turn-handler orchestration + regression cleanup

- Finalized the direct per-phase turn-handler orchestration refactor and removed the remaining brittle Step Functions string-order assertions in [cdk/test/application-stage.test.ts](cdk/test/application-stage.test.ts) that depended on the old serialized JSON layout for the RETREATS/BUILDS infra-failure paths.
- Validation evidence: `cd /workspaces/diplomacy-agentic/cdk && npm test -- --runInBand` passed with 1/1 test suites and 16/16 tests passing.
- The change stays focused on the new architecture: the actual orchestration flow is validated by the synthesized template and the stable Lambda-presence assertions rather than exact ordering of serialized state-machine fragments.

### 2026-08-30 — CDK model-override context param; deployed Grok to Russia/Italy; fixed stale-Orchestration modelId bug at the root

- Added `agentModelId` / `agentModelId:<POWER>` CDK context override in `agent-stack.ts`
  (`resolveModelId`) so a single power's model can be overridden at synth time for
  testing without editing `config/default-game-config.json`. Verified via `cdk synth -c`.
- Set RUSSIA/ITALY to `global.xai.grok-4.6` in `config/default-game-config.json`, deployed to
  `dev/Agent` + `dev/Data`. Clarified for the record: this JSON file is read at synth time in two
  places — `agent-stack.ts` (bakes Harness `ModelId` + IAM policy ARNs) and `data-stack.ts`
  (publishes the SSM `/ai-diplomacy/<stage>/default-game-config` parameter that `create_game.py`/
  `game_config.py` validate runtime requests against) — editing the JSON alone does nothing until
  `cdk deploy` runs for both.
- **Production bug found and root-caused**: execution `b2165f7a-...` failed with
  `AccessDeniedException` — RUSSIA's harness role denied `bedrock:InvokeModelWithResponseStream` on
  the Claude inference-profile ARN. Cause: `orchestration-stack.ts`'s old `PrepareNegotiation` Pass
  state baked `props.harnessModelIds[power]` — a value frozen in the Step Functions
  `DefinitionString` at whatever point `dev/Orchestration` was *last deployed* — so after
  `dev/Agent`/`dev/Data` picked up Grok for Russia/Italy but `dev/Orchestration` didn't, the state
  machine kept injecting the stale `eu.anthropic.claude-sonnet-5` modelId into RUSSIA's harness
  invocation payload while RUSSIA's (freshly updated) IAM policy only allowed Grok. Confirmed via
  `cdk diff dev/Orchestration`. Immediate fix: `cdk deploy dev/Orchestration`.
- **Structural fix (root cause elimination)**: removed the `harnessModelIds` CDK-stack-to-stack
  prop entirely (`orchestration-stack.ts`, `application-stage.ts`). The Step Functions definition
  now sources `modelId` at *runtime* from the already-validated game config
  (`$.config.powers.<POWER>.modelId`) instead of a value frozen at CDK synth time, via a two-Pass-
  state pattern (`ComputeHarnessModels` builds the per-power `{power, harnessArn, modelId}` array
  as a nested field since ASL `Parameters` must be a top-level JSON object, not a bare array; a
  second `PrepareNegotiation` Pass then uses `InputPath`/`ResultPath` with no `Parameters` to
  relocate that nested array to `$.harnesses`). This permanently removes the class of bug above —
  Agent stack and Orchestration stack can now be redeployed independently and never disagree on
  which model a power uses. Note: the per-call `modelId` override into `InvokeHarness` still exists
  and is still needed (unrelated reason — the `AWS::BedrockAgentCore::Harness` CFN resource has no
  `thinking`/`additionalModelRequestFields` property, so those must be attached at invoke time).
- Validation: `tsc --noEmit` clean; updated 2 stale CDK jest assertions unrelated to this session's
  code changes but exposed by it (one asserted 7/7 powers on `eu.anthropic.claude-sonnet-5`, stale
  since the Grok change above; one regexp asserted `PrepareNegotiation` immediately followed
  `BOARD_STATE`/`AUSTRIA` in the same `Fn::Join` string chunk, now `ComputeHarnessModels` is there
  instead since `PrepareNegotiation`'s JSON falls in a later chunk after the per-power
  `Fn::ImportValue` interruptions) — 16/16 CDK jest pass; `eslint` clean. Deployed
  `dev/Orchestration`; `cdk diff` confirmed the baked literal `modelId` strings were replaced by
  `"modelId.$":"$.config.powers.<POWER>.modelId"` JSONPath references.
- Not done this session: `demo` stage untouched (no deploys there); full Python suite
  (`pytest engine/ agents/ api/ config/ orchestration/`) not re-run (no Python files changed this
  session).

### 2026-08-29 — `allowedTools` regression: broke 100% of Harness tool calls, reverted same day

- Implemented and deployed a per-phase `allowedTools` restriction (`agents/harness_bridge.py`'s
  `_allowed_tools_for_phase`, restricting the Harness's static `Tools` list per invocation) plus a
  `NEGOTIATION_READY` frame (written by `orchestration/negotiation_writer.py` whenever a power signals
  readiness via `end_negotiation`/`submit_orders`, rendered in the Replay UI's Negotiations tab).
- The very next live game (`42204e3c-...`) failed **100% of every Harness invocation** — every power,
  every phase, and the Narrator — all with `AgentMalformedOutputError("Harness returned no tool use")`.
  Root cause not confirmed (no CloudWatch log access at the time — see the `DescribeLogGroups` fix
  above). Reverted the `allowedTools` kwarg and `_allowed_tools_for_phase` entirely the same day;
  restored the explicit prompt-text warning against calling `submit_orders` during negotiation; kept
  the independent `NEGOTIATION_READY` frame/UI work (not implicated, no reason to believe it's related).
  Documented as a "do not use `allowedTools`" lesson in repo memory and `PLAN.md` §6.
- Split `docs/iam/agentic-developer-policy.json`'s log-access statement (list-type `Describe*` actions
  can't be tag-scoped; separated into an unconditioned statement) so future CloudWatch log debugging
  is actually possible — needs `docs/iam/setup-agentic-developer.sh` re-run with elevated credentials
  to take effect.
- Validation: 298 Python tests pass after the revert; ruff/mypy clean (one pre-existing, unrelated
  `E501` in `harness_bridge.py`'s `_describe_build_location`, confirmed via `git stash`). Redeployed
  `dev/Agent`.
- Next: once log access is restored, confirm what `allowedTools` actually does server-side before ever
  reconsidering it; otherwise no further action needed — the revert is the fix.

### 2026-08-29 — Root-caused negotiation stalling + missed orders; switched to Claude Sonnet 5

- Switched all 7 power Harnesses from Claude Haiku 4.5 to `eu.anthropic.claude-sonnet-5` with adaptive
  thinking (`effort: "low"`), applied via a per-call `InvokeHarness` `model.bedrockModelConfig`
  override in `agents/harness_bridge.py` (the CFN `Harness` resource itself has no `thinking`/
  `toolChoice` property). Narrator Harness deliberately omits `modelId`, stays on fixed Haiku, no
  thinking.
- Root-caused and fixed the `submit_orders` tool-name-overloading bug described above (added
  `end_negotiation`). Applied "the basics" from a separate `MALFORMED_OUTPUT` investigation: preserved
  the real exception detail (`{error!r}`) in `AgentMalformedOutputError` messages instead of a generic
  string, and gave every Lambda an explicit CDK-managed tagged `logs.LogGroup`.
- Validation: 297+ Python tests, 16/16 CDK jest, ruff/mypy/eslint/prettier/tsc all clean. Deployed
  `dev/Agent` + `dev/Orchestration`.

### 2026-08-28 — Deployed all six `dev` stacks; two post-deploy bugs fixed

- Fixed a deploy-blocking Lambda asset size bug (`web/node_modules` wasn't excluded, pushed
  `HarnessBridge` over Lambda's 250MB unzipped limit).
- Fixed games that finished naturally staying stuck at `status: "RUNNING"` forever — added
  `api/step_functions.py` (`reconcile_status`, reused by `abort_game.py`/`get_game.py`/`list_games.py`)
  to reconcile `Games.status` against the real Step Functions execution status on read.
- Validation: 312 Python tests, CDK tsc/eslint/prettier/jest all clean. Verified live: created a real
  minimal-config game via the local API server, confirmed status flipped `RUNNING` → `COMPLETED`.

### 2026-09-05 — Consolidated Narrator and Diary into dedicated per-phase Lambdas (matching Negotiation/Orders/Retreats/Builds)

- Narrator and Diary previously never got the "consolidate into one Lambda that invokes the
  Harness and writes its own frames" treatment applied earlier to Negotiation/Orders/Retreats/
  Builds — they still ran through the generic `agents.harness_bridge.lambda_handler` Lambda
  defined in `agent-stack.ts` plus a separate `FrameWriter` Step Functions task, an inconsistency
  with no remaining functional reason. Added `narrator_turn_handler`/`diary_turn_handler` (+
  `_write_narrator_degraded`/`_write_diary_degraded`) to `agents/harness_bridge.py` following the
  existing `*_turn_handler` pattern: invoke once, write the `NARRATION`/`DIARY_ENTRY` frame
  directly via `write_frames`, and resolve `AgentTimeoutError`/`AgentMalformedOutputError` into a
  `DEGRADED_EVENT` frame internally (`fallback: "SKIP"`) rather than surfacing them to Step
  Functions — a missed narration/diary entry never blocks the game. Removed the now-fully-unused
  `HarnessBridge` Lambda (+ layer, log group, IAM policy) from `cdk/lib/agent-stack.ts`; added
  `NarratorTurn`/`DiaryTurn` Lambda definitions to `cdk/lib/orchestration-stack.ts` (narrator
  scoped to `narratorHarnessArn` only, diary scoped to all seven national harness ARNs) and
  replaced the old multi-state Narrator/Diary state-machine sections (`InvokeNarratorHarness` →
  `CheckNarrateCall` → `WriteNarrationFrame`/`SkipNarration` etc.) with single `LambdaInvoke` tasks
  plus a generic `States.ALL` catch, matching the other four phases. The old generic
  `lambda_handler` function itself was intentionally left unchanged/still exported — it remains
  exercised by pre-existing generic-dispatch tests in `agents/tests/test_adapters.py` and is no
  longer wired to any deployed Lambda.
- Updated `cdk/test/application-stage.test.ts`: removed assertions for the deleted `HarnessBridge`
  Lambda/IAM policy (IAM::Policy count 9→8, Lambda::Function count 1→0 for the Agent stack), added
  assertions for the new `NarratorTurn`/`DiaryTurn` Lambdas, and rewrote the `DefinitionString`
  `Match.arrayWith` regex sequence for the new state names/shapes — the trickiest part was that
  `Match.stringLikeRegexp` only matches within a single `Fn::Join` string *chunk* (split wherever
  a CFN intrinsic like `Fn::ImportValue`/`Fn::GetAtt` is interpolated), so a literal ARN reference
  (`harnessArn: props.narratorHarnessArn`, used only by Narrator) splits the JSON differently than
  a `"harnessArn.$": "$.harnessArn"` JSONPath reference (used by Diary and everything else) — a
  regex spanning text that's actually on both sides of an interpolated value silently fails to
  match with a "closest match" diff that looks identical. Added 10 new pytest tests (success,
  no-tool-call, TIMEOUT, MALFORMED_OUTPUT paths for both handlers) to `agents/tests/test_adapters.py`.
- Also discovered and cleaned up an unrelated environment issue: `/tmp` (a separate 16G tmpfs) was
  completely full of ~150 leftover `cdk.out*` asset-staging directories from prior `cdk synth`/test
  runs, causing `ENOSPC` failures during `npm test`'s Docker image asset staging for the Engine
  Lambda; `rm -rf /tmp/cdk.out*` resolved it (safe/reversible, not a code fix).
- Validation: `pytest agents/tests/test_adapters.py -q` (44 passed) and
  `pytest engine/ agents/ api/ config/ orchestration/ -q` (325 passed); `ruff check`/`mypy` clean on
  touched Python files; `npx tsc --noEmit`/`npm run lint` clean in `cdk/`; full `npm test` in
  `cdk/` — 14/16 passed, the only 2 failures (`provisions managed Harness execution with private
  AgentCore Memory`, dev+demo) are a pre-existing, unrelated `ApiFormat` catalog/fixture drift for
  `nvidia.nemotron-super-3-120b` confirmed via `git stash` to fail identically on unmodified `main`
  — out of scope for this change. `npx cdk synth --quiet dev/Orchestration` succeeds.



### 2026-09-06 — Fixed `VITE_API_BASE_URL must be configured` on the deployed dev site

- Root cause: `make deploy.web`/`build.web` ran `npm run build` without ever injecting
  `VITE_API_BASE_URL`/`VITE_COGNITO_DOMAIN`/`VITE_COGNITO_CLIENT_ID`; Vite bakes `VITE_*` vars into
  the bundle at build time, and no `web/.env*` file existed in the workspace (only
  `web/.env.example`), so the deployed CloudFront site had none of them set.
- Fix: added a `web.env` Makefile target that reads the `AiDiplomacy-Api-<namespace>` stack's
  `ApiUrl`/`UserPoolClientId`/`UserPoolDomainUrl` `CfnOutput`s via `aws cloudformation
  describe-stacks` and writes `web/.env.production.local` (already covered by the
  `web/.env.*.local` gitignore pattern); `build.web` now depends on it so both `make build.web` and
  `make deploy.web` regenerate it automatically before `npm run build`. Documented in
  `web/README.md`.
- Validation: `make web.env namespace=dev` + `make deploy.web namespace=dev` — built, synced to
  `aidiplomacy-web-dev-sitebucket*`, and invalidated the CloudFront distribution successfully.
