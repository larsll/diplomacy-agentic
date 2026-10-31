# Development Environment

See [AGENTS.md](../AGENTS.md) for the canonical build/test commands. This page covers the *why*
behind the devcontainer and local-vs-deploy split; it doesn't duplicate the command list.

## Devcontainer rationale

The mix of CDK (TypeScript), Lambda code (Python), a container-image Lambda (`pydip`), Step
Functions Local, and `moto` benefits from a reproducible, sandboxed environment:

- **Node LTS** — CDK CLI, `aws-cdk-lib`, the React/Cloudscape web app.
- **Python 3.14** — `engine/`, `lib/agents/`, `lib/api/`, `lib/config/`, `lib/orchestration/`
  (supported by AWS Lambda on Amazon Linux 2023).
- **Docker-in-Docker** — required for the `pydip` container-image Lambda build, Step Functions
  Local, and `moto`'s Docker-backed extras.
- **AWS CLI v2 + CDK CLI**, with a mounted (not baked-in) `~/.aws` for credentials.
- A repository-local `.venv` (Python 3.14) — never install project packages into the system
  interpreter or a user site.

**Network egress:** since an agent has bash access inside the container, outbound network is worth
restricting to what's actually needed — package registries (npm, PyPI), AWS endpoints, and
Bedrock — rather than left wide open.

**Git/GitHub identity does not survive container rebuilds.** `~/.gitconfig` and `gh`'s auth state
live under `$HOME`, which isn't persistently mounted; a rebuild wipes `git config --global user.*`
and `gh auth login` state. Known gap — re-run both after each rebuild.

## Local vs. deploy

**Local (inner loop, inside the devcontainer):**
- Levels 0–2 testing (see [testing-strategy.md](testing-strategy.md)), `cdk synth`, `cdk diff`,
  `cdk-nag` checks — fast, free, no shared-state risk.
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

- `run_smoke_game.py` — starts a state-machine execution directly (bypasses the API/Cognito),
  waits for a terminal status, and prints a frame-count summary. `--max-game-turns 1` runs a single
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
USD budget; do not catalog one until a token/quota allowance exists (tracked as follow-up work).

**Provision the key** (never put it in the repo, CDK context, environment variables, or chat):

```bash
aws secretsmanager create-secret --no-cli-pager --name ai-diplomacy/<stage>/ollama-cloud \
  --secret-string '{"apiKey":"<paste key>"}'   # or --secret-string file://… from a secure prompt
```

Use a dedicated key with the provider's spending limit set where it offers one. Optionally encrypt
the secret with a customer-managed KMS key.

**Enable the provider** by importing the secret by ARN (a reference only) in CDK context, then
deploy:

```bash
cd cdk && npx cdk deploy -c namespace=<you> \
  -c externalProviders='{"ollama-cloud":{"secretArn":"arn:aws:secretsmanager:<region>:<account>:secret:<name>-<suffix>"}}'
```

A binding may add `"kmsKeyArn"`. Any other property (such as an `apiKey`) is rejected at synth.
Only the Runtime role receives `secretsmanager:GetSecretValue` (and `kms:Decrypt` through Secrets
Manager) on that exact secret; the API and developer roles do not.

**Rotate or revoke:** `aws secretsmanager put-secret-value --no-cli-pager --secret-id … --secret-string …`.
Runtimes pick the new value within five minutes (immediately after a provider 401/403) without
restarting sessions or losing conversations. Revoking the key at the provider, or deleting the
secret, degrades affected turns as `PROVIDER_AUTH_FAILED` / `PROVIDER_NOT_CONFIGURED`. To audit
access, search CloudTrail for `GetSecretValue` on the secret.

**Roll back:** redeploy without the `externalProviders` context. The provider is disabled
(new games using it are rejected; the SPA greys it out) and the Runtime role loses access to the
secret. Delete the secret and revoke the provider key separately.

**Add a catalog entry** only after it passes live conformance:

```bash
PYTHONPATH=lib python -m scripts.check_model_catalog --stage <you> --models ollama-cloud/<modelId>
```

The check makes two real forced-tool-use calls and verifies usage is reported for the exact
`(provider, modelId)`. Record the result in the PR that adds the entry. Hugging Face IDs must be
pinned (`org/model:backend`); prefer `apiFormat: "responses"` and justify any `chat_completions`
entry with `responsesIncompatibility` and `conformanceEvidence`.

## Linting, formatting, type-checking

**Python** (`engine/`, `lib/agents/`, `lib/api/`, `lib/config/`, `lib/orchestration/`, `scripts/`):
`ruff` for linting, `ruff format` for formatting, `mypy` for type checking — worth being strict
here since `GameConfig` and `Frame` payloads flow through many layers.

**TypeScript** (`cdk/`, `web/`): `eslint` (`@typescript-eslint`) + `prettier`.

**Infrastructure:** `cdk-nag` runs as part of `cdk synth`, applying AWS Solutions rule packs
against every stack — the highest-leverage linting addition for a CDK project (overly broad IAM,
missing encryption, public S3 buckets). Findings on anything touching Cognito, DynamoDB, or the API
Gateway authorizer are build-breaking; suppress with an explicit, commented justification for
anything deliberately out of scope for a demo.

Code review runs against the checklist in [checklists/code-review.md](checklists/code-review.md)
before any PR is considered done.
