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

**CI (`.github/workflows/ci.yml`):** Level 0–2 tests, lint, `cdk synth`, on every push — no deploy
credentials needed for the base checks.

**There is no CDK deploy pipeline yet** (`cdk/lib/pipeline-stack.ts` referenced in earlier planning
does not exist) — deploys are manual, human-triggered `make deploy`/`make deploy.web` runs against
a chosen `namespace`. See [deferred-work.md](deferred-work.md).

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
