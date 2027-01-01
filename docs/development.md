# Development Environment

See [AGENTS.md](../AGENTS.md) for the canonical build/test commands. This page covers the *why*
behind the devcontainer and local-vs-deploy split; it doesn't duplicate the command list.

## Devcontainer rationale

The mix of CDK (TypeScript), Lambda code (Python), a container-image Lambda (`pydip`) and AWS
Emulator flow tests benefits from a reproducible, sandboxed environment:

- **Node LTS** — CDK CLI, `aws-cdk-lib`, the React/Cloudscape web app.
- **Python 3.14** — `engine/`, `lib/agents/`, `lib/api/`, `lib/config/`, `lib/orchestration/`
  (supported by AWS Lambda on Amazon Linux 2023).
- **Docker-in-Docker** — required for the `pydip` container-image Lambda build and the bundled
  Python Lambda layers at `cdk synth`. (`moto` and the AWS Emulator flow tests don't need it.)
- **AWS CLI v2 + CDK CLI**, with a mounted (not baked-in) `~/.aws` for credentials.
- A repository-local `.venv` (Python 3.14) — never install project packages into the system
  interpreter or a user site.

**Network egress:** since an agent has bash access inside the container, outbound network is worth
restricting to what's actually needed — package registries (npm, PyPI), AWS endpoints, and
Bedrock — rather than left wide open.

**Home directory persists across rebuilds.** `$HOME` is a named Docker volume
(`ai-diplomacy-home`), so `~/.gitconfig`, `gh` auth state, `~/.aws` and shell history survive
container rebuilds. Set them once per volume; they are lost only if the volume is deleted.

## Local vs. deploy

**Local (inner loop, inside the devcontainer):**
- Levels 0–2 testing (see [testing-strategy.md](testing-strategy.md)), `cdk synth`, `cdk diff`,
  `cdk-nag` checks — fast, free, no shared-state risk. `make coverage` reports Python, web and
  CDK coverage (see [testing-strategy.md](testing-strategy.md)).
- `make test.emulator` — plays short games on the synthesized state machine in AWS Emulator
  (offline, no spend) before a change reaches a deployed stage; see
  [tests/emulator/README.md](../tests/emulator/README.md).
- `cdk deploy` to a personal/sandbox namespace (`make deploy namespace=<you>`) for iterating
  against real AWS services without affecting a shared environment.

**Keeping `cdk synth` fast:** `make synth`/`diff`/`deploy` prune stale assets from `cdk/cdk.out`
afterwards (`make cdk.prune`). CDK never deletes old `asset.<hash>` directories and hashes the
whole directory on every synth (cdk-nag runs as a validation plugin), so a stale `cdk.out` grew to
GBs and made synth several times slower. Pruning keeps the current assets, so Docker-bundled
layers are not re-bundled. The AgentCore Runtime image uses the repo root as its build context,
filtered by an allowlist in the root `.dockerignore`; when you change a `COPY` line in
`runtime/diplomacy_turn_agent/Dockerfile`, update that allowlist too. The CDK jest setup removes
the temporary cloud assemblies its tests create (`aws-cdk-lib/testhelpers/jest-autoclean`; set
`CDK_NO_CLEAN_TESTS=1` to keep them when debugging).
**CI (`.github/workflows/ci.yml`):** Level 0–2 tests, lint, `cdk synth`, on every push — no deploy
credentials needed for the base checks.

### Running live game scripts

`scripts/` contains tools that talk to a **deployed stage** (real Step Functions execution, real
Bedrock/AgentCore calls — they incur real spend):

- `run_smoke_game.py` — starts a game directly (bypasses the API/Cognito) the way `POST /games`
  does: the stage's default config from SSM, the game's META item (the budget gate needs it), then
  the state-machine execution. It waits for a terminal status and prints a frame-count summary. `--max-game-turns 1` runs a single
  year (3 seasons). Keep `--max-negotiation-rounds` / `--max-messages-per-round` low unless a fuller
  run is intended.
- `watch_game.py` — polls a game's frames and prints them as they land (handy while a run is in
  flight).
- `report_game.py` — one-shot human-readable report of a finished game.

**`PYTHONPATH=lib` is required** when invoking these directly, because the agent/API/config
packages live under `lib/` while `scripts/` and `engine/` stay at the repo root (see `pyproject.toml`).
Running without it fails with `ModuleNotFoundError: No module named 'config'`.

- `PYTHONPATH=lib .venv/bin/python -m scripts.run_smoke_game --stage dev --max-game-turns 1`
- `PYTHONPATH=lib .venv/bin/python -m scripts.watch_game --stage dev --game-id <id>`

`make` targets don't hit this — the Makefile already does `export PYTHONPATH := lib` — but any
`python -m scripts.*` you run by hand (including from an agent terminal) must set it explicitly.
All `aws` calls in these scripts and in manual inspection should pass `--no-cli-pager`.

**There is no CDK deploy pipeline yet** (`cdk/lib/pipeline-stack.ts` referenced in earlier planning
does not exist) — deploys are manual, human-triggered `make deploy`/`make deploy.web` runs against
a chosen `namespace`. See [deferred-work.md](deferred-work.md).

## External model providers

`ollama-cloud` and `huggingface` are optional and **off by default**. When a power uses one,
prompts, game state, and private press are sent to that provider outside AWS, so enabling it is an
explicit operator decision per deployment. Subscription-billed models are not limited by the game's
USD budget; until a token/quota allowance exists (follow-up work), only the provider plan's quota
limits them.

**Enable the provider** by listing it in `build.config` (or on the command line) and deploying:

```bash
# build.config
externalProviders=ollama-cloud        # comma-separated: ollama-cloud,huggingface
```

```bash
make deploy
```

The agent stack creates the secret `ai-diplomacy/<namespace>/<provider>` holding
`{"apiKey":""}`. Until you fill it in, turns using the provider degrade as
`PROVIDER_NOT_CONFIGURED`. The secret is deleted with the stack unless `retain=true`.

**Store the key** in that secret (never in the repo, CDK context, environment variables, or chat).
`read -s` keeps it out of your terminal and shell history:

```bash
read -rs KEY && aws secretsmanager put-secret-value --no-cli-pager --region eu-central-1 \
  --secret-id ai-diplomacy/<namespace>/ollama-cloud \
  --secret-string "$(jq -nc --arg k "$KEY" '{apiKey:$k}')"; unset KEY
```

The Secrets Manager console works as well. Use a dedicated key with the provider's spending limit
set where it offers one. CloudFormation does not overwrite the stored value on later deploys.

**Use an existing secret** instead (for example one encrypted with a customer-managed KMS key) by
importing it by ARN through JSON context:

```bash
make deploy externalProviders='{"ollama-cloud":{"secretArn":"arn:aws:secretsmanager:<region>:<account>:secret:<name>-<suffix>","kmsKeyArn":"arn:aws:kms:…"}}'
```

`kmsKeyArn` is optional and needs `secretArn`. Any other property (such as an `apiKey`) is
rejected at synth. Either way, only the Runtime role receives `secretsmanager:GetSecretValue` (and
`kms:Decrypt` through Secrets Manager) on that exact secret; the API and developer roles do not.

**Rotate or revoke:** `put-secret-value` again with the new key.
Runtimes pick the new value within five minutes (immediately after a provider 401/403) without
restarting sessions or losing conversations. Revoking the key at the provider, or deleting the
secret, degrades affected turns as `PROVIDER_AUTH_FAILED` / `PROVIDER_NOT_CONFIGURED`. To audit
access, search CloudTrail for `GetSecretValue` on the secret.

**Roll back:** redeploy without `externalProviders`. The provider is disabled (new games using it
are rejected; the SPA greys it out), the Runtime role loses access, and a created secret is deleted
unless `retain=true`. Revoke the provider key separately; delete an imported secret yourself.

**Add a catalog entry** only after it passes live conformance:

```bash
PYTHONPATH=lib python -m scripts.check_model_catalog --stage <you> --models ollama-cloud/<modelId>
```

The check prompts for two real tool calls and verifies usage is reported for the exact
`(provider, modelId)`. Record the result in the PR that adds the entry. Hugging Face IDs must be
pinned (`org/model:backend`); prefer `apiFormat: "responses"` and justify any `chat_completions`
entry with `responsesIncompatibility` and `conformanceEvidence`.

For Ollama thinking models, check the supported levels and default with
`curl -s https://ollama.com/api/show -d '{"model":"<modelId>"}'` (the `thinking` field) and set
`additionalParams: {"reasoning": {"effort": "<level>"}}` to one of those exact names: an
unsupported name (such as `medium` for GLM-5.3) silently falls back to the model default. GLM-5.3
defaults to `max` and, uncapped, did not reach a tool call within the 90 s per-call deadline.

To add thinking presets, keep the current `additionalParams` as the base, then add a `reasoning`
object with `label`, `default`, and ordered `levels` (`id`, `label`, `additionalParams`). Patches
merge recursively; a `null` value deletes an inherited key. The default patch must reproduce the
base. Converse patches must be under `additionalModelRequestFields`; budget tokens must be below
`maxTokens`. Run the check for every level against a deployed Runtime and record both tool calls,
usage, and latency. It offers tools in auto mode, not a forced provider `tool_choice` (which can
conflict with Anthropic thinking). Claude 4.7 and later reject manual `thinking.type: enabled`
with `budget_tokens`; use adaptive thinking and effort instead
([Anthropic documentation](https://platform.claude.com/docs/en/build-with-claude/extended-thinking)).
Claude Sonnet 5.5 and Opus 5.5 reject `thinking.type: disabled`; Haiku 5.5 accepts it only at
high effort or below. Extra-high effort requires adaptive thinking and may need a larger
output limit and call timeout; validate it on a deployed stage before relying on it
([thinking support](https://platform.claude.com/docs/en/build-with-claude/thinking-troubleshooting)).
New presets in #233 are enabled at the creator's request but
remain unverified until these checks and a smoke game are run:

```bash
PYTHONPATH=lib python -m scripts.check_model_catalog --stage <you> --models bedrock-runtime/<modelId>
PYTHONPATH=lib python -m scripts.check_model_catalog --stage <you> --models bedrock-runtime/<modelId> --reasoning-level high
PYTHONPATH=lib python -m scripts.run_smoke_game --stage <you> --max-game-turns 1 --reasoning-level AUSTRIA=adaptive-high
```

Check the chosen model and level in the stage defaults before running the smoke command. Both
scripts incur real spend. Avoid levels that exceed `modelCallTimeoutSeconds`, and re-run conformance
when provider capabilities change.

## Python dependency pins

`requirements-dev.txt` pins `openai` and `strands-agents` to the versions locked in
`runtime/diplomacy_turn_agent/uv.lock`, which is what the AgentCore Runtime image ships, so tests
run against the same libraries as production. Bump both together: update the lock file with
`uv lock --upgrade-package <name>` (in `runtime/diplomacy_turn_agent/`) and change the matching pin
in `requirements-dev.txt`.

## Linting, formatting, type-checking

**Python** (`engine/`, `lib/agents/`, `lib/api/`, `lib/config/`, `lib/orchestration/`, `scripts/`):
`ruff` for linting, `ruff format` for formatting, `mypy` for type checking — worth being strict
here since `GameConfig` and `Frame` payloads flow through many layers.

**TypeScript** (`cdk/`, `web/`): `eslint` (`@typescript-eslint`) + `prettier`.

**Infrastructure:** `cdk-nag` applies the AWS Solutions rule pack to every stack (overly broad IAM,
missing encryption, public S3 buckets). The pack is registered by `enableNagChecks` in
`cdk/lib/nag.ts`; cdk-nag 3 ignores a pack that is only constructed, so never call
`new AwsSolutionsChecks(...)` on its own. `cdk synth` writes findings to `validation-report.json`
but does not fail on them; `cdk/test/nag.test.ts` does, so `make test.cdk` and CI break on any
finding. Fix findings where practical. A finding that is deliberately accepted for a demo goes into
`NAG_EXCEPTIONS` in `cdk/lib/nag.ts` with a rule pattern, a construct-path pattern and a reason
(patterns, because IAM5 finding ids embed resolved tokens and cannot be acknowledged one by one).

Code review runs against the checklist in [checklists/code-review.md](checklists/code-review.md)
before any PR is considered done.
