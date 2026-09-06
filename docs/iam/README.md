# IAM setup: `AiDiplomacy-AgenticDeveloper`

A single IAM role, `AiDiplomacy-AgenticDeveloper`, that can deploy the ai-diplomacy CDK stacks and fully
manage/debug every resource those stacks create — and nothing outside that scope. An IAM user
that can only assume that role holds the actual long-lived credentials, so no static access key
ever carries the full permission set directly.

## Why a role + a user, not just a user

- The **user** (`AiDiplomacy-AgenticDeveloper`) has exactly one permission: `sts:AssumeRole` on the
  `AiDiplomacy-AgenticDeveloper` role ARN. Its access key is the only long-lived secret in this setup.
- The **role** (`AiDiplomacy-AgenticDeveloper`) holds the actual deploy + debug permissions (see
  [agentic-developer-policy.json](agentic-developer-policy.json)) and is only assumable by that
  one user. Assuming it produces short-lived STS credentials.
- If the access key ever leaks, the blast radius is still bounded by the role's policy (nothing
  outside this app), and the key itself can be rotated (`aws iam create-access-key` /
  `delete-access-key`) without touching the role.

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
  Lambda functions, CloudWatch Log groups, and the web SPA's CloudFront distribution (for `make
  deploy.web`'s cache invalidation). The tag is applied app-wide in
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
  reading them.

Also worth noting: `ecr:GetAuthorizationToken` and `cloudformation:ListStacks` cannot be scoped by
resource ARN — AWS requires `Resource: "*"` for both. Both are metadata-only (they let you obtain a
registry login token / list stack *names*), not access to other accounts' data.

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
2. Creates (or updates, if already present) the `AiDiplomacy-AgenticDeveloper` role and its permissions
   policy, and the `AiDiplomacy-AgenticDeveloper` user and its assume-role-only policy.
3. Creates an access key for the user, **unless** a `[ai-diplomacy-base]` profile already exists
   in `~/.aws-ai-diplomacy/credentials` (the script never overwrites or rotates an existing key).
4. Writes `~/.aws-ai-diplomacy/{config,credentials}` — **not your real `~/.aws`** — so
   `AWS_PROFILE=ai-diplomacy` transparently assumes the role via the user's key.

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

## Why a dedicated directory, not your real `~/.aws`

The devcontainer bind-mounts `~/.aws-ai-diplomacy` (not `~/.aws`) to `~/.aws` inside the container
(see [devcontainer.json](../../.devcontainer/devcontainer.json)). If it mounted your real `~/.aws`,
the container — and anything running in it, including an agent — would see every profile on your
host: personal admin credentials, other projects, all of it. That defeats the point of scoping
`AiDiplomacy-AgenticDeveloper` down to this app's resources. With a dedicated directory, the container (and the
AWS Toolkit extension's connection picker, which reads the same files) can only ever see the one
scoped profile.

## Using it

```bash
export AWS_PROFILE=ai-diplomacy
aws sts get-caller-identity   # should show the AiDiplomacy-AgenticDeveloper role's assumed-role ARN
cd cdk && npx cdk deploy AiDiplomacy-Data-dev  # etc.
```

Inside the devcontainer this works with no extra configuration, since `~/.aws-ai-diplomacy` is
mounted as the container's `~/.aws`. Running it directly on the host (outside the container)
instead needs `AWS_CONFIG_FILE=~/.aws-ai-diplomacy/config AWS_SHARED_CREDENTIALS_FILE=~/.aws-ai-diplomacy/credentials`
alongside `AWS_PROFILE`, since it isn't your host's default `~/.aws`.

## Codespaces and the Copilot coding agent

Neither GitHub Codespaces nor the async Copilot coding agent has your `~/.aws-ai-diplomacy`
directory to bind-mount, so each gets scoped AWS access a different way.

**Codespaces** (an interactive human session, not a GitHub Actions job) can't obtain a GitHub OIDC
token, so it still uses the base-user access key created above, delivered as Codespaces secrets:

1. Read the base-user access key out of the local profile (never re-create a new key just for
   this): `aws configure get aws_access_key_id --profile ai-diplomacy-base` and the matching
   `aws_secret_access_key`.
2. Configure two **Codespaces secrets** (repo Settings > Secrets and variables > Codespaces):
   `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` — the `AiDiplomacy-AgenticDeveloper` user's key.
3. `.devcontainer/post-create.sh` builds the `ai-diplomacy-base`/`ai-diplomacy` profile pair from
   those secrets on first Codespace creation. No-op if the secrets aren't configured.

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

This grants the same scoped role as local development — never wider. Regardless of scope, the
coding agent must never use this access to run `cdk deploy`, `cdk destroy`, or other mutating
commands autonomously (see `AGENTS.md`).


