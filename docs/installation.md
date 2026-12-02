# Installation guide (new machine, new AWS account)

End-to-end setup from nothing: local tooling, a fresh AWS account, a first deployment, and a first
game. For day-to-day commands afterwards see [../AGENTS.md](../AGENTS.md) and
[development.md](development.md).

Everything deploys to **`eu-central-1`** (hard-coded in [ai-diplomacy.ts](../cdk/bin/ai-diplomacy.ts)).
Deployments are keyed by a **namespace** (default `dev`); every stack is named
`AiDiplomacy-<Stack>-<namespace>`.

## Overview

| Part | What you do | Section |
| --- | --- | --- |
| Local | Pick the devcontainer or install Docker, Node, Python 3.14, AWS CLI natively; enable arm64 emulation (binfmt) | [1](#1-local-prerequisites) |
| Repo | Install Python, CDK and web dependencies; run the offline tests | [2](#2-get-the-code-and-install-dependencies) |
| AWS account | Admin access, Bedrock model access, CDK bootstrap, scoped deploy user | [3](#3-prepare-the-aws-account) |
| Deploy | `make deploy`, create a Cognito user | [4](#4-deploy) |
| Verify | Smoke game, open the web app | [5](#5-verify) |

You can work in the **devcontainer** (recommended; also works in GitHub Codespaces) or install the
tools **natively**. Pick one in section 1; sections 2–5 are the same for both.

## 1. Local prerequisites

### 1.1 Option A: devcontainer (recommended)

[.devcontainer/](../.devcontainer) builds an Ubuntu 26.04 image with Python 3.14, the AWS CLI v2,
`git`, `jq` and `make`, and adds Node LTS, Docker-in-Docker and the GitHub CLI as devcontainer
features. The VS Code extensions (Python/Pylance, ESLint, Prettier, AWS Toolkit, GitHub Pull
Requests) are installed automatically. `AWS_PROFILE` is preset to `ai-diplomacy` and `.venv/bin` is
put on `PATH`. Because Docker runs inside the container, your host Docker setup does not matter.

**Local (VS Code + Docker):**

1. Install [VS Code](https://code.visualstudio.com/), the **Dev Containers** extension
   (`ms-vscode-remote.remote-containers`) and Docker (Desktop, or Engine on Linux).
2. Clone the repo and open it:

   ```bash
   git clone https://github.com/larsll/diplomacy-agentic.git
   code diplomacy-agentic
   ```

3. Run **Dev Containers: Reopen in Container** from the command palette. The first build takes
   several minutes. The container user is named after your host `$USER` (falling back to `vscode`);
   the home directory is a named Docker volume (`ai-diplomacy-home`), so shell history, git/`gh`
   settings and `~/.aws` survive restarts and rebuilds.
4. In the container terminal, set up git and GitHub once (they are not carried over from the host):

   ```bash
   git config --global user.name "Your Name"
   git config --global user.email "you@example.com"
   gh auth login
   ```

5. Continue with [1.4 (binfmt)](#14-enable-arm64-emulation-binfmt), then
   [2](#2-get-the-code-and-install-dependencies) (the repo is already cloned; start at
   `make install`). Skip 1.2; 1.3 (public ECR login) still applies in step 3.5.

**GitHub Codespaces:** on the repository page choose *Code → Codespaces → Create codespace*; no
local tools are needed except a browser or VS Code. Codespaces can pick up AWS credentials from
secrets; see 3.5.

**AWS credentials are not shared with the host.** The container's `~/.aws` is separate from your
host's on purpose: only the scoped deploy profile from step 3.4 should be copied in, never your
admin credentials (see [iam/README.md](iam/README.md#why-a-dedicated-directory-not-your-real-aws)).
Run the admin-only steps 3.1–3.4 on the host, or in the container with a temporary `admin` profile
that you delete afterwards.

### 1.2 Option B: install the tools natively

| Tool | Version | Why |
| --- | --- | --- |
| Git | any | clone the repo |
| Docker (Engine or Desktop) | recent, with `buildx` | CDK builds the engine Lambda image, bundles Python Lambda layers, and builds the **linux/arm64** AgentCore Runtime image |
| Node.js | current LTS (the CDK app and web use `@types/node` 24+) | CDK app (`cdk/`) and SPA (`web/`); the `cdk` CLI itself comes from `cdk/node_modules`, no global install needed |
| Python | **3.14** (`python3.14` + `venv`) | engine, Lambda sources, scripts, tests |
| AWS CLI | v2 | bootstrap, deploy, scripts; always pass `--no-cli-pager` |
| `make`, `jq`, `curl`, `unzip` | any | Makefile targets and helpers |
| `gh` (optional) | any | opening pull requests |

Ubuntu 26.04 (matches the devcontainer; Python 3.14 is in the default repositories):

```bash
sudo apt-get update
sudo apt-get install -y python3.14 python3.14-venv python3.14-dev make jq curl unzip git

# Node LTS (any method works; nvm shown)
curl -fsSL https://raw.githubusercontent.com/nvm-sh/nvm/master/install.sh | bash
exec $SHELL -l && nvm install --lts

# AWS CLI v2 (x86_64; use awscli-exe-linux-aarch64.zip on arm64)
curl -fsSL https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip -o awscliv2.zip
unzip -q awscliv2.zip && sudo ./aws/install && rm -rf aws awscliv2.zip

# Docker: https://docs.docker.com/engine/install/ubuntu/ ; then allow your user to use it
sudo usermod -aG docker "$USER"   # log out and back in afterwards
```

macOS: `brew install python@3.14 node awscli jq make gh` and install Docker Desktop.
Windows: use WSL2 (Ubuntu 26.04) with Docker Desktop's WSL integration and follow the Ubuntu steps.
If your OS has no `python3.14` package, install it with `uv python install 3.14` or `pyenv`; the
Makefile calls `python3.14` when it creates `.venv`, so it must be on `PATH`.

Check:

```bash
docker version && docker buildx version
node --version && npm --version
python3.14 --version
aws --version
```

### 1.3 Docker credentials for public ECR (later)

The Runtime image builds `FROM public.ecr.aws/...`. Anonymous pulls are rate-limited; once your AWS
credentials exist (step 3.5) run `make docker.login` before deploying. It is skipped automatically
when no credentials are found.

### 1.4 Enable arm64 emulation (binfmt)

AgentCore Runtime requires **linux/arm64** container images
([agent-stack.ts](../cdk/lib/agent-stack.ts) uses `Platform.LINUX_ARM64`, and `make build.runtime`
passes `--platform linux/arm64`). On an **x86_64** machine (typical PC, most Codespaces and the
devcontainer) Docker can only build and run arm64 layers if QEMU user-mode emulation is registered
with the kernel through `binfmt_misc`.

- **Apple Silicon / arm64 Linux / Graviton:** nothing to do (native).
- **Docker Desktop (Mac/Windows):** QEMU/binfmt for arm64 is bundled; nothing to do.
- **Linux Docker Engine, devcontainer or Codespaces on x86_64:** register it once:

  ```bash
  docker run --privileged --rm tonistiigi/binfmt --install arm64
  ```

  (Alternative on Debian/Ubuntu hosts: `sudo apt-get install -y qemu-user-static binfmt-support`.)

Verify; this must print `aarch64`:

```bash
docker run --rm --platform linux/arm64 public.ecr.aws/docker/library/alpine uname -m
```

binfmt registrations live in the kernel, so they are **lost on reboot** and, in a devcontainer or
Codespace, whenever the underlying VM restarts. If `cdk deploy` later fails with
`exec format error` or `no match for platform in manifest`, repeat this step.
The Docker-in-Docker daemon in the devcontainer is privileged, so the `--privileged` command works
there as well.

## 2. Get the code and install dependencies

```bash
git clone https://github.com/larsll/diplomacy-agentic.git
cd diplomacy-agentic
make install          # .venv (Python 3.14) + cdk/ npm install + web/ npm install
source .venv/bin/activate
```

`make install` runs `install.python`, `install.cdk` and `install.web`. Never install packages with
global `pip`; everything goes into `.venv`.

Run the offline checks (no AWS account or Docker needed):

```bash
make test.python test.scripts
make test.cdk
```

Optional: `make test.emulator` plays short games on the synthesized state machine in AWS Emulator
(Linux only, several GiB RAM; see [../tests/emulator/README.md](../tests/emulator/README.md)).

## 3. Prepare the AWS account

This assumes an existing AWS account in which you may create IAM users, roles and CloudFormation
stacks.

### 3.1 Configure an admin identity

Configure the CLI with an administrative identity (IAM Identity Center user, or an IAM user with
`AdministratorAccess`), **in a separate profile** so it is never mixed up with the scoped deploy
profile:

```bash
aws configure --profile admin          # or: aws configure sso --profile admin
# Default region name: eu-central-1
export AWS_PROFILE=admin
aws sts get-caller-identity --no-cli-pager
```

The admin identity is used only for steps 3.2–3.4. Day-to-day deploys use the scoped profile from
step 3.5.

### 3.2 Enable Bedrock model access (console, one time)

Bedrock model access is opt-in per account, region and model. A missing grant is **not** a
deploy-time error; it appears later as an `AccessDeniedException` in a game turn.

1. Open the Amazon Bedrock console in **eu-central-1** → *Model access* (or the model catalog).
2. Request/enable access for every model you want to use. The defaults in
   [default-game-config.json](../lib/config/default-game-config.json) use Anthropic Claude Sonnet,
   OpenAI GPT, xAI Grok, Google Gemma, Qwen and OpenAI GPT-OSS; the full list is in
   [model-catalog.json](../lib/config/model-catalog.json). The deployed Runtime role is granted the
   whole catalog, so enable at least the models of the default game config, plus any you select in
   the UI.
3. Third-party (Marketplace) models need a one-time, account-wide **AWS Marketplace subscription**
   that is accepted by an identity with Marketplace permissions (your admin). The runtime roles lack
   `aws-marketplace:Subscribe`, so an unsubscribed model returns 403.
4. If the account is new, check your Bedrock **service quotas** (tokens/requests per minute) in
   Service Quotas; new accounts often start with low limits that cause throttling and degraded turns.

After the first deploy you can probe every catalog entry against the live Runtime (small real spend):

```bash
PYTHONPATH=lib python -m scripts.check_model_catalog --stage dev
```

### 3.3 Bootstrap CDK (once per account and region)

This app uses its own bootstrap qualifier, `aidiplo` (set in [cdk.json](../cdk/cdk.json)), so its
roles, asset bucket and ECR repository are not shared with other CDK apps. Run as the **admin**
profile:

```bash
export AWS_PROFILE=admin
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text --no-cli-pager)
cd cdk
npx cdk bootstrap "aws://${ACCOUNT_ID}/eu-central-1" \
  --qualifier aidiplo \
  --toolkit-stack-name CDKToolkit-AiDiplomacy
cd ..
```

The bootstrap step in `docs/iam/setup-agentic-developer.sh` is commented out, so this must be done
by hand. The qualifier must stay `aidiplo`: the scoped IAM policy references the bootstrap roles
`cdk-aidiplo-*`.

### 3.4 Create the scoped deploy user (recommended)

[docs/iam/setup-agentic-developer.sh](iam/setup-agentic-developer.sh) creates the
`AiDiplomacy-AgenticDeveloper` IAM user (plus a GitHub-OIDC-only role used by the Copilot coding
agent), attaches a policy limited to this app's resources, creates an access key, and writes a CLI
profile `ai-diplomacy` into `~/.aws-ai-diplomacy/` (not your real `~/.aws`). Run it once as admin:

```bash
export AWS_PROFILE=admin
docs/iam/setup-agentic-developer.sh
```

If you forked the repo, override `GITHUB_REPO`, `GITHUB_OWNER_ID` and `GITHUB_REPO_ID` (see
[iam/README.md](iam/README.md)); they only affect the OIDC role, not local deploys.

If you would rather deploy with your admin profile, skip this step; everything below works with it
too, but you lose the blast-radius limit.

### 3.5 Use the scoped profile

On the host (outside a devcontainer):

```bash
export AWS_CONFIG_FILE=~/.aws-ai-diplomacy/config
export AWS_SHARED_CREDENTIALS_FILE=~/.aws-ai-diplomacy/credentials
export AWS_PROFILE=ai-diplomacy
```

Inside the devcontainer/Codespace (`~/.aws` starts empty; `AWS_PROFILE=ai-diplomacy` is preset):

```bash
aws configure --profile ai-diplomacy      # key and secret from ~/.aws-ai-diplomacy/credentials; region eu-central-1
```

For Codespaces you can instead provide `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY` as Codespaces
secrets; see [iam/README.md](iam/README.md#codespaces-and-the-copilot-coding-agent).

Check, then log Docker in to public ECR (see 1.3):

```bash
aws sts get-caller-identity --no-cli-pager     # ARN ends in user/AiDiplomacy-AgenticDeveloper
make docker.login
```

## 4. Deploy

### 4.1 Optional configuration

`cp build.config.example build.config` (gitignored) and edit; command-line values
(`make deploy namespace=alice`) override it.

| Key | Meaning |
| --- | --- |
| `namespace` | deployment name; default `dev`. Use a personal one (e.g. your name) to avoid collisions |
| `retain` | `true` keeps stateful resources (S3, Cognito) on destroy |
| `webDomainName` | custom SPA domain; **requires an existing Route 53 hosted zone** for it in this account. Leave empty to use the CloudFront domain |
| `externalProviders` | `ollama-cloud,huggingface`; off by default, sends data outside AWS. See [development.md](development.md#external-model-providers) |
| `hungAfterSeconds` | test-only |

Note that `cdk/cdk.context.json` contains a cached hosted-zone lookup of the original author; it is
only used when `webDomainName` is set, and CDK refreshes it for your own zone.

### 4.2 Preview and deploy

```bash
make synth namespace=dev      # optional: first run builds Docker bundling assets; takes a while
make deploy namespace=dev
```

`make deploy` = `deploy.cdk` (all six stacks: Data, Engine, Agent, Orchestration, Api, Web) +
`deploy.web` (reads the Api stack outputs, builds the SPA, syncs it to S3, invalidates CloudFront).
The first run is slow: it builds the engine image and the arm64 Runtime image (emulated, so
several minutes on x86) and creates the AgentCore Harness/Memory resources for the seven powers.
CDK prompts for approval of IAM changes; answer `y`.

### 4.3 Create a Cognito user

Users are admin-created only (no self-signup, sign-in by e-mail, passwords of at least 12
characters). Get the pool ID, then create a user and add it to `GameCreators` (create + read) or
`GameViewers` (read-only):

```bash
POOL_ID=$(aws cloudformation describe-stacks --stack-name AiDiplomacy-Api-dev \
  --query "Stacks[0].Outputs[?OutputKey=='UserPoolId'].OutputValue" --output text --no-cli-pager)

aws cognito-idp admin-create-user --user-pool-id "$POOL_ID" --username you@example.com \
  --user-attributes Name=email,Value=you@example.com Name=email_verified,Value=true \
  --no-cli-pager        # Cognito e-mails a temporary password

aws cognito-idp admin-add-user-to-group --user-pool-id "$POOL_ID" --username you@example.com \
  --group-name GameCreators --no-cli-pager
```

Group changes take effect at the next sign-in.

## 5. Verify

Open the site URL (the `SiteUrl` output of `AiDiplomacy-Web-dev`):

```bash
aws cloudformation describe-stacks --stack-name AiDiplomacy-Web-dev \
  --query "Stacks[0].Outputs[?OutputKey=='SiteUrl'].OutputValue" --output text --no-cli-pager
```

Sign in, change the temporary password, and start a game from **New Game**.

Cheaper first test, one game year (three seasons) directly against the state machine, with real but
small Bedrock spend:

```bash
PYTHONPATH=lib python -m scripts.run_smoke_game --stage dev --max-game-turns 1
PYTHONPATH=lib python -m scripts.watch_game --stage dev --game-id <id>     # in a second terminal
```

The default game budget is USD 5 per game (`budget.maxSpendUsd`); lower it in the New Game form
if you want a tighter cap.

## Local development against the deployed backend

- `make local.web` serves the SPA against the deployed API (needs `web/.env.local`, see
  [../web/README.md](../web/README.md)).
- `make local.api` and `make local.web-local-api` run the API handlers locally without Cognito or
  API Gateway (the Data, Engine, Agent and Orchestration stacks must still be deployed).

## Teardown

```bash
make destroy namespace=dev
```

Resources are removed unless `retain=true` was used. The CDK bootstrap stack
(`CDKToolkit-AiDiplomacy`), the IAM user/role/policy from 3.4, and Marketplace subscriptions are
not touched; delete them separately if you want a fully clean account.

## Troubleshooting

| Symptom | Likely cause / fix |
| --- | --- |
| `exec format error`, `no match for platform in manifest: not found` | arm64 emulation missing; redo [1.4](#14-enable-arm64-emulation-binfmt) |
| `ModuleNotFoundError: No module named 'config'` | run Python scripts with `PYTHONPATH=lib` (the Makefile sets it) |
| `python3.14: not found` while running `make install` | install Python 3.14 (step 1.2) |
| Docker `toomanyrequests` when pulling `public.ecr.aws/...` | run `make docker.login` |
| `Missing required context "namespace"` | pass `namespace=<name>` or set it in `build.config` |
| `cdk deploy` cannot assume `cdk-aidiplo-*` roles / "bootstrap stack version" errors | bootstrap (3.3) was not run in this account and region with qualifier `aidiplo` |
| Game turns degrade with `AccessDeniedException` or 403 | Bedrock model access or Marketplace subscription missing (3.2) |
| Frequent throttling | raise Bedrock service quotas for the models used |
| Everything else stuck on a stale `cdk.out` | `make cdk.prune` |
