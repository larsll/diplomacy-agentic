import { Validations } from "aws-cdk-lib";
import { AwsSolutionsChecks, NagPackProps } from "cdk-nag";
import { IConstruct } from "constructs";

export interface NagException {
  // Matched against the full finding id, e.g. `AwsSolutions-IAM5[Resource::*]`.
  readonly rule: RegExp;
  // Matched against the construct path, e.g. `dev/Api/UserPool/Resource`.
  readonly path: RegExp;
  readonly reason: string;
}

// Findings that are deliberately accepted for this demo. cdk-nag 3 only acknowledges exact finding
// ids, and IAM5 ids embed resolved tokens (logical ids, cross-stack output names, the namespace),
// so exceptions are matched by pattern here instead of `Validations.of(...).acknowledge()`.
// Every entry needs a reason; prefer fixing a finding over adding an exception.
export const NAG_EXCEPTIONS: readonly NagException[] = [
  {
    rule: /^AwsSolutions-L1$/,
    path: /\/Resource$/,
    reason:
      "Lambdas deliberately run Python 3.14 to match the engine and the agent runtime; the rule " +
      "flags any runtime that is not the newest one this CDK version knows about.",
  },
  {
    rule: /^AwsSolutions-IAM4\[Policy::.*:policy\/service-role\/AWSLambdaBasicExecutionRole\]$/,
    path: /\/ServiceRole\/Resource$/,
    reason:
      "CDK's default Lambda execution role. It only grants log writes; replacing it with a " +
      "per-function inline policy for 17 functions is tracked as follow-up work.",
  },
  {
    rule: /^AwsSolutions-IAM4\[Policy::.*:policy\/service-role\/AmazonAPIGatewayPushToCloudWatchLogs\]$/,
    path: /\/RestApi\/CloudWatchRole\/Resource$/,
    reason:
      "The account-level API Gateway logging role must use this AWS managed policy; it has no " +
      "customer-managed equivalent.",
  },
  {
    rule: /^AwsSolutions-IAM5\[Resource::\*\]$/,
    path: /\/(Agent\/RuntimeRole|Orchestration\/GameStateMachine\/Role|Api\/\w+\/ServiceRole|Web\/SiteCertificate\/CertificateRequestorFunction\/ServiceRole)\/DefaultPolicy\/Resource$/,
    reason:
      "Actions that do not support resource-level permissions: X-Ray segments/telemetry/sampling, " +
      "ecr:GetAuthorizationToken, CloudWatch Logs delivery and log-group discovery, " +
      "Step Functions Describe*/ListActivities, the Bedrock bearer-token calls and the ACM " +
      "certificate requestor used only with a custom web domain.",
  },
  {
    rule: /^AwsSolutions-IAM5\[Resource::.*:\*\]$/,
    path: /\/(GameStateMachine\/Role|\w+\/ServiceRole)\/DefaultPolicy\/Resource$/,
    reason:
      "Lambda invoke and Step Functions StopExecution/DescribeExecution grants are scoped to " +
      "this stack's own functions, state machine and its executions; the :* suffix covers " +
      "versions, aliases and execution names.",
  },
  {
    rule: /^AwsSolutions-IAM5\[Resource::.*\/index\/\*\]$/,
    path: /\/ServiceRole\/DefaultPolicy\/Resource$/,
    reason: "DynamoDB grants cover the table's own global secondary indexes.",
  },
  {
    rule: /^AwsSolutions-IAM5\[Resource::arn:.*:bedrock:.*:foundation-model\/.+\]$/,
    path: /\/Agent\/RuntimeRole\/DefaultPolicy\/Resource$/,
    reason:
      "Foundation-model ARNs come from the model catalog; the region is a wildcard because " +
      "cross-region inference profiles route to any region in their geography.",
  },
  {
    rule: /^AwsSolutions-S1$/,
    path: /\/Web\/SiteBucket\/Resource$/,
    reason:
      "Private SPA asset bucket reachable only through CloudFront origin access control; " +
      "server access logs would need a second bucket for no demo value.",
  },
  {
    rule: /^AwsSolutions-SMG4$/,
    path: /\/Agent\/ProviderSecret\w+\/Resource$/,
    reason:
      "Opt-in external provider secrets hold an API key the operator pastes in by hand; the " +
      "provider issues it, so Secrets Manager cannot rotate it automatically.",
  },
  {
    rule: /^AwsSolutions-CFR[1-4]$/,
    path: /\/Web\/Distribution\/Resource$/,
    reason:
      "Demo SPA: no geo restriction, WAF or CloudFront access logging. Without a custom domain " +
      "the default *.cloudfront.net certificate also ignores the minimum TLS version.",
  },
  {
    rule: /^AwsSolutions-COG[28]$/,
    path: /\/Api\/UserPool\/Resource$/,
    reason:
      "Admin-created users only, no self sign-up; MFA and Cognito advanced security (a paid " +
      "feature plan) are out of scope for a demo.",
  },
  {
    rule: /^AwsSolutions-APIG3$/,
    path: /\/Api\/RestApi\/DeploymentStage\.[^/]+\/Resource$/,
    reason:
      "No AWS WAF in front of the API; every method requires a Cognito token and the API is " +
      "a demo.",
  },
];

// Wraps the AWS Solutions pack to drop findings covered by NAG_EXCEPTIONS.
export class ProjectNagChecks extends AwsSolutionsChecks {
  public constructor(scope?: IConstruct, props?: NagPackProps) {
    super(scope, props);
  }

  public override validateScope(
    scope: IConstruct,
  ): ReturnType<AwsSolutionsChecks["validateScope"]> {
    const report = super.validateScope(scope);
    const violations = report.violations.flatMap((violation) => {
      const violatingResources = violation.violatingResources.filter(
        (resource) =>
          !NAG_EXCEPTIONS.some(
            (exception) =>
              exception.rule.test(violation.ruleName) &&
              exception.path.test(resource.constructPath ?? ""),
          ),
      );
      return violatingResources.length > 0 ? [{ ...violation, violatingResources }] : [];
    });
    return { ...report, success: violations.length === 0, violations };
  }
}

// Registers the pack with the app's validations. cdk-nag 3 does nothing unless it is registered
// through `Validations.of(app).addPlugins(...)`; constructing the pack alone is a silent no-op.
export function enableNagChecks(app: IConstruct, props?: NagPackProps): void {
  Validations.of(app).addPlugins(new ProjectNagChecks(app, props));
}
