import { Stack, StackProps } from "aws-cdk-lib";
import { Construct } from "constructs";

// Lowercase alphanumeric + hyphens, 1-8 chars, can't start/end with a hyphen. Keeps every
// namespace-derived resource name (Cognito domain prefix, AgentCore harness/memory names,
// Step Functions state machine name, etc.) within its service's length/charset limits.
const NAMESPACE_PATTERN = /^[a-z0-9]([a-z0-9-]{0,6}[a-z0-9])?$/;

export function validateNamespace(namespace: string): void {
  if (!NAMESPACE_PATTERN.test(namespace)) {
    throw new Error(
      `Invalid namespace "${namespace}": must be 1-8 lowercase alphanumeric characters or ` +
        'hyphens, and must not start or end with a hyphen (e.g. "dev", "prod", "alice").',
    );
  }
}

// Shared by every `lambda.Code.fromAsset(repoRoot + "/lib", { exclude })` call
// (orchestration-stack.ts, api-stack.ts). lib/ only holds agents/api/config/orchestration
// (see pyproject.toml), so nothing outside it (cdk/, web/, docs/, .venv, .git, etc.) is ever
// walked or zipped in the first place; this just excludes dev-tool caches that get generated
// inside lib/ itself by running pytest/mypy/ruff locally.
export const REPO_CODE_ASSET_EXCLUDES = [
  ".mypy_cache/**",
  ".pytest_cache/**",
  ".ruff_cache/**",
  "**/__pycache__/**",
  "**/*.py[cod]",
];

export interface StageStackProps extends StackProps {
  readonly namespace: string;
  // Whether stateful resources (S3 bucket, Cognito user pool) survive stack deletion.
  // Set for persistent deployments (e.g. "prod"); left off for disposable/sandbox ones.
  readonly retain?: boolean;
}

export abstract class StageStack extends Stack {
  public readonly namespace: string;
  public readonly retain: boolean;

  protected constructor(scope: Construct, id: string, props: StageStackProps) {
    super(scope, id, props);
    validateNamespace(props.namespace);
    this.namespace = props.namespace;
    this.retain = props.retain ?? false;
  }
}
