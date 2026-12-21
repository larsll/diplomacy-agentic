# IAM setup: `AiDiplomacy-AgenticDeveloper`

An IAM user and an IAM role, both named `AiDiplomacy-AgenticDeveloper`, that can deploy the
ai-diplomacy CDK stacks and fully manage/debug every resource those stacks create — and nothing
outside that scope. Both carry the exact same permissions policy; which one you use depends on
how you're authenticating (see below).

## Why both a user and a role

- The **user** (`AiDiplomacy-AgenticDeveloper`) holds a long-lived access key with
  [agentic-developer-policy.json](agentic-developer-policy.json) attached directly. This is what
  humans (local dev, Codespaces) authenticate as.
- The **role** (`AiDiplomacy-AgenticDeveloper`) holds the same policy, but is only assumable via
  GitHub Actions OIDC (`sts:AssumeRoleWithWebIdentity`) — no static credentials at all. This is
  what the Copilot coding agent's workflow authenticates as (see below).
- Either way, the blast radius if a credential leaks is bounded by that one shared policy —
  nothing outside this app's resources.

## What the permissions actually cover

[agentic-developer-policy.json](agentic-developer-policy.json) is scoped two ways, because CDK's
default resource naming isn't consistent across services:

- **Name-based** where CDK reliably includes the stack name (`AiDiplomacy-*`): CloudFormation
  stacks, the CDK bootstrap roles/asset bucket/asset ECR repo for this app's bootstrap qualifier
  (`aidiplo`), and the web SPA's site bucket (`aidiplomacy-web-*-sitebucket*`, for `make
  deploy.web`'s `aws s3 sync`) — since S3 bucket names are globally unique across *all* AWS
  accounts (not just this one), that statement also adds a `s3:ResourceAccount` condition so the
  name pattern can't match a bucket owned by someone else.
- **Tag-based** (`aws:ResourceTag/Application = ai-diplomacy`) where it doesn't: DynamoDB tables,
  Lambda functions, CloudWatch Log groups, Cognito user pools (for creating users and adding them
  to groups, see `docs/installation.md` §4.3), and the web SPA's CloudFront distribution (for
  `make deploy.web`'s cache invalidation). The tag is applied app-wide in
  [ai-diplomacy.ts](../../cdk/bin/ai-diplomacy.ts) via `Tags.of(app).add(...)`.

The game's Step Functions state machine ([orchestration-stack.ts](../../cdk/lib/orchestration-stack.ts))
is given an explicit `AiDiplomacy-*` name for the same reason: CDK's own default naming for state
machines doesn't include the stack name. Unlike DynamoDB/Lambda/Logs, individual **executions can't
be tagged at all** (Step Functions' `TagResource` API only accepts `stateMachine`/`activity` ARNs),
so tag-based scoping was never an option for `DescribeExecution`/`GetExecutionHistory` — the
explicit name is what makes name-based scoping possible there.

One known gap, called out inline in the policy:

- **Bedrock AgentCore** `Harness`/`Memory` resources are named `Diplomacy<Stage><Power>` in
  [agent-stack.ts](../../cdk/lib/agent-stack.ts), not `AiDiplomacy-*`, and it's unverified whether
  this (newer) resource type supports tag-based IAM conditions at all. The policy matches on that
  name pattern instead. The same applies to the CloudWatch log groups AgentCore auto-creates for
  each Harness runtime (`/aws/bedrock-agentcore/runtimes/harness_Diplomacy*`) — they aren't
  created through our CDK stacks, so they never pick up the app-wide `Application` tag; the policy
  has a separate name-pattern-scoped statement (`LogsReadOnOurAgentCoreRuntimeLogGroups`) for
  reading them. That statement also covers the Lambda and Step Functions log groups by name
  (`/aws/lambda/AiDiplomacy-*`, `/aws/vendedlogs/states/AiDiplomacy-*`).

CDK asset publishing goes through the bootstrap file/image publishing roles, so the policy only
grants read access (`s3:GetObject`/`ListBucket`, `ecr:BatchGetImage` etc.) directly on the asset
bucket and repo. SSM access on `/ai-diplomacy/*` is likewise read-only.

Also worth noting: `ecr:GetAuthorizationToken`, `ecr-public:GetAuthorizationToken`,
`sts:GetServiceBearerToken` (used by `make docker.login` to authenticate `docker` to
`public.ecr.aws`), and `cloudformation:ListStacks` cannot be scoped by resource ARN — AWS requires
`Resource: "*"` for all four. All are metadata-only (they let you obtain a registry login token /
list stack *names*), not access to other accounts' data. The same applies to `lambda:ListFunctions`,
`states:ListStateMachines`, `logs:DescribeLogGroups`/`DescribeLogStreams`/`DescribeQueries`/`StopQuery` and
`bedrock:ListFoundationModels`/`ListInferenceProfiles`/`GetFoundationModelAvailability` (model
discovery; statement `ListAndQueryControlNotResourceScopableByAwsDesign`, restricted to
`eu-central-1`).

The `DenyDestroyingOurResources` statement explicitly denies deleting the resources themselves
(DynamoDB tables/backups, Lambda functions, state machines, AgentCore memory/harness/runtime, S3
buckets) even though the Allow statements use service wildcards. Item-level deletes (`DeleteItem`,
used by `lib/api/delete_game.py` when run locally) and `states:StopExecution` stay allowed.
Teardown still works through CloudFormation (`cloudformation:*` on the stacks), which deletes via
its own service role. There is deliberately no prod/non-prod split in this policy: the same
permissions apply to every namespace.

Access Analyzer's `validate-policy` reports two `ALLOW_WITH_UNSUPPORTED_TAG_CONDITION_KEY_FOR_SERVICE`
suggestions (DynamoDB, Lambda). They are false positives for the wildcard actions: the key is
supported on the table/index/function resource types and works in practice (tagged resources are
accessible, other apps' resources are denied). Real findings (`ERROR`, `SECURITY_WARNING`) should
be zero.

The policy must stay under IAM's 6144-character managed-policy limit (whitespace excluded, after
`ACCOUNT_ID`/`QUALIFIER` are substituted); prefer merging statements with identical conditions over
adding new ones.

## One-time setup

Run this **manually**, from a shell with your own elevated AWS credentials (not an agent's sandbox
role) — it creates IAM entities and a long-lived access key:

```bash
docs/iam/setup-agentic-developer.sh
```

This:

1. Runs `cdk bootstrap` for this app's dedicated qualifier (`aidiplo`, matching
   [cdk.json](../../cdk/cdk.json)'s `@aws-cdk/core:bootstrapQualifier`), so its bootstrap
   roles/asset bucket/asset ECR repo aren't shared with any other CDK app in the account.
2. Creates (or updates, if already present) the `AiDiplomacy-AgenticDeveloper` user and role, and
   attaches a shared customer-managed policy (`AiDiplomacy-AgenticDeveloperPermissions`) to both.
   A managed policy is used instead of an inline one because the permissions policy exceeds the
   2048-byte inline-policy limit for IAM users (roles allow up to 10240 bytes inline, but a single
   managed policy attached to both keeps them in sync).
3. Creates an access key for the user, **unless** an `[ai-diplomacy]` profile already exists
   in `~/.aws-ai-diplomacy/credentials` (the script never overwrites or rotates an existing key).
4. Writes `~/.aws-ai-diplomacy/{config,credentials}` — **not your real `~/.aws`** — so
   `AWS_PROFILE=ai-diplomacy` uses the user's key directly.

Re-running the script is safe: the role/user/policies are updated in place, and an existing access
key is left alone.

Environment variables to override the defaults: `QUALIFIER`, `REGION`, `ROLE_NAME`, `USER_NAME`,
`TOOLKIT_STACK_NAME`, `PROFILE_NAME`, `AWS_DIR`, `GITHUB_REPO`, `GITHUB_OWNER_ID`, `GITHUB_REPO_ID`.

`GITHUB_OWNER_ID`/`GITHUB_REPO_ID` matter because GitHub Actions OIDC tokens for repositories
created (or opted in) after July 15, 2026 use *immutable subject claims* --
`repo:OWNER@OWNER_ID/REPO@REPO_ID:ref:...` instead of the plain-name format -- and the trust
policy's `sub` condition must match whichever format this repo's tokens actually use. Confirm by
decoding a token's own claims (never print the raw token itself) in a workflow step:
```bash
TOKEN=$(curl -sS -H "Authorization: Bearer ${ACTIONS_ID_TOKEN_REQUEST_TOKEN}" \
  "${ACTIONS_ID_TOKEN_REQUEST_URL}&audience=sts.amazonaws.com" | jq -r '.value')
echo "${TOKEN}" | cut -d. -f2 | base64 -d | jq '{aud, sub, repository_id, repository_owner_id}'
```

## External provider API keys

Ollama Cloud and Hugging Face keys live in Secrets Manager secrets (value `{"apiKey": "..."}`;
by default the stack creates `ai-diplomacy/<namespace>/<provider>` empty and the operator fills it
with their own credentials) and are never in the repo, CDK context, or this role's reach: the
AgentDeveloper role gets no `secretsmanager:GetSecretValue` on them, and only the AgentCore
Runtime role can read the one secret bound per provider. Use a dedicated, spend-limited key per
stage, rotate with `put-secret-value`, revoke at the provider, and audit reads via CloudTrail
`GetSecretValue` events. Enabling a provider sends prompts and private press to a third party;
see [../development.md](../development.md#external-model-providers).

## Why a dedicated directory, not your real `~/.aws`

`setup-agentic-developer.sh` writes the profile to `~/.aws-ai-diplomacy` (not your real `~/.aws`)
on the **host**. The devcontainer does not bind-mount that directory (or any other host `~/.aws`)
into the container: `~/.aws` inside the container starts empty. The container's home directory is
a named Docker volume (see [devcontainer.json](../../.devcontainer/devcontainer.json)), so whatever
you copy in survives restarts and rebuilds, but it is never shared with the host. If it mounted your real `~/.aws`, the container — and anything running in it, including
an agent — would see every profile on your host: personal admin credentials, other projects, all
of it. That defeats the point of scoping `AiDiplomacy-AgenticDeveloper` down to this app's
resources. Keeping the profile in a dedicated host directory means only the one scoped profile
ever needs to be copied in, and never anything else from your real `~/.aws`.

## Using it

`devcontainer.json` sets `AWS_PROFILE=ai-diplomacy` for you, but the container's `~/.aws` starts
empty, so a **local devcontainer** needs a one-time `aws configure` to copy in the credentials
`setup-agentic-developer.sh` already created on the host:

```bash
aws configure --profile ai-diplomacy
# AWS Access Key ID / Secret Access Key: from ~/.aws-ai-diplomacy/credentials on the host
# (aws configure get aws_access_key_id/aws_secret_access_key --profile ai-diplomacy \
#  --config-file ~/.aws-ai-diplomacy/config --shared-credentials-file ~/.aws-ai-diplomacy/credentials
#  run on the host, outside the container, to read them back out)
# Default region name: eu-central-1
```

`~/.aws` lives in the persistent home volume, so this survives restarts and rebuilds; repeat it only
if you delete the `ai-diplomacy-home` volume (or rotate the access key). Once done:

```bash
aws sts get-caller-identity   # should show the AiDiplomacy-AgenticDeveloper user's ARN
cd cdk && npx cdk deploy AiDiplomacy-Data-dev  # etc.
```

Running outside the devcontainer instead (directly on the host) needs
`AWS_CONFIG_FILE=~/.aws-ai-diplomacy/config AWS_SHARED_CREDENTIALS_FILE=~/.aws-ai-diplomacy/credentials`
alongside `AWS_PROFILE=ai-diplomacy`, since it isn't your host's default `~/.aws`.

## Codespaces and the Copilot coding agent

Neither GitHub Codespaces nor the async Copilot coding agent has your `~/.aws-ai-diplomacy`
directory to bind-mount, so each gets scoped AWS access a different way.

**Codespaces** (an interactive human session, not a GitHub Actions job) can't obtain a GitHub OIDC
token, so it still uses the user's access key created above, delivered as Codespaces secrets:

1. Read the access key out of the local profile (never re-create a new key just for this):
   `aws configure get aws_access_key_id --profile ai-diplomacy` and the matching
   `aws_secret_access_key`.
2. Configure two **Codespaces secrets** (repo Settings > Secrets and variables > Codespaces):
   `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` (the `AiDiplomacy-AgenticDeveloper` user's key).
   Codespaces exposes these as environment variables in the container.
3. Same one-time step as the local devcontainer (see "Using it" above), sourced from those
   env vars instead of typed by hand:
   ```bash
   aws configure set aws_access_key_id "$AWS_ACCESS_KEY_ID" --profile ai-diplomacy
   aws configure set aws_secret_access_key "$AWS_SECRET_ACCESS_KEY" --profile ai-diplomacy
   aws configure set region eu-central-1 --profile ai-diplomacy
   ```

**The Copilot coding agent** runs `copilot-setup-steps.yml` as a normal GitHub Actions job, so it
uses GitHub's OIDC identity provider instead — no long-lived keys or secrets at all:

1. `docs/iam/setup-agentic-developer.sh` creates the `token.actions.githubusercontent.com` OIDC
   provider and adds a trust-policy statement letting workflows from this repo (any branch/PR —
   the coding agent works on ephemeral branches) assume the role via
   `sts:AssumeRoleWithWebIdentity`.
2. Configure `AWS_ROLE_ARN` — `arn:aws:iam::<account-id>:role/AiDiplomacy-AgenticDeveloper` — as a
   **variable** (not a secret; it isn't sensitive) in both repo Settings > Secrets and variables >
   Actions and Settings > Copilot > Coding agent, so it resolves for the coding agent's real
   sessions and for our own push/PR validation runs of the workflow file.
3. `.github/workflows/copilot-setup-steps.yml` requests an OIDC token (`permissions: id-token:
   write`) and calls `aws-actions/configure-aws-credentials`, which exchanges it for short-lived
   credentials via `role-to-assume` — no `aws-access-key-id`/`aws-secret-access-key` inputs needed.
4. The coding agent's own AWS CLI calls (run via its Bash tool during a session, as opposed to
   `copilot-setup-steps.yml`, which runs as a separate Actions job the firewall doesn't cover)
   are still blocked by Copilot's integrated network firewall unless the AWS endpoints are
   allowlisted: repo Settings > Copilot > Internet access > Custom allowlist, add the regional
   service domains actually used (e.g. `cloudformation.eu-central-1.amazonaws.com`,
   `sts.amazonaws.com`, `logs.eu-central-1.amazonaws.com`, `dynamodb.eu-central-1.amazonaws.com`,
   `lambda.eu-central-1.amazonaws.com`, `states.eu-central-1.amazonaws.com`,
   `bedrock-agentcore.eu-central-1.amazonaws.com`) rather than a blanket `amazonaws.com`. See
   [Customizing or disabling the firewall for GitHub Copilot](https://docs.github.com/en/copilot/how-tos/copilot-on-github/customize-copilot/customize-the-firewall).

This grants the same scoped permissions as local development — never wider. Regardless of scope, the
coding agent must never use this access to run `cdk deploy`, `cdk destroy`, or other mutating
commands autonomously (see `AGENTS.md`).


