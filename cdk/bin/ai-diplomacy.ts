#!/usr/bin/env node
import { App, Tags } from "aws-cdk-lib";
import { AwsSolutionsChecks } from "cdk-nag";

import { AiDiplomacyStage } from "../lib/application-stage";
import { parseExternalProvidersContext } from "../lib/external-providers";

const app = new App();
const env = {
  account: process.env.CDK_DEFAULT_ACCOUNT,
  region: "eu-central-1",
};

// Required: -c namespace=<name>, e.g. `npx cdk deploy --all -c namespace=dev`.
// Optional: -c retain=true keeps stateful resources (S3 bucket, Cognito user pool) on stack
// deletion; use it for persistent deployments (e.g. the "prod" namespace).
const namespace = app.node.tryGetContext("namespace") as string | undefined;
if (!namespace) {
  throw new Error(
    'Missing required context "namespace". Pass it with -c namespace=<name>, ' +
      'e.g. "npx cdk deploy --all -c namespace=dev".',
  );
}
const retain = app.node.tryGetContext("retain") === "true";
// Optional: registered domain (e.g. "example.com") whose Route 53 hosted zone already exists.
// The SPA is served from `diplomacy-\u003cnamespace\u003e.\u003cwebDomainName\u003e` via a CloudFront alias
// and Route 53 A/AAAA records; `HostedZone.fromLookup` resolves (and verifies) the zone.
const webDomainName = app.node.tryGetContext("webDomainName") as string | undefined;
// Optional: opt-in external model providers. Either a comma-separated list of names, which creates
// a secret `ai-diplomacy/<namespace>/<provider>` holding an empty apiKey for the operator to fill:
//   -c externalProviders=ollama-cloud
// or a JSON object that imports existing secrets by ARN (an empty binding also creates one):
//   -c externalProviders='{"ollama-cloud":{"secretArn":"arn:aws:secretsmanager:<region>:<account>:secret:<name>-<suffix>"}}'
// Each binding takes only `secretArn` (complete ARN) and optional `kmsKeyArn`; key values are never
// accepted here and are fetched by the runtime role from Secrets Manager at invocation time.
const externalProviders = parseExternalProvidersContext(
  app.node.tryGetContext("externalProviders"),
);
// Optional: -c hungAfterSeconds=<n> sets how long a running game may produce no frames before the
// API reports it as HUNG (default 3600). Lower it only to test the hung-game paths.
const hungAfterSecondsContext = app.node.tryGetContext("hungAfterSeconds") as
  string | number | undefined;
const hungAfterSeconds =
  hungAfterSecondsContext === undefined || hungAfterSecondsContext === ""
    ? undefined
    : Number(hungAfterSecondsContext);
if (
  hungAfterSeconds !== undefined &&
  !(Number.isInteger(hungAfterSeconds) && hungAfterSeconds > 0)
) {
  throw new Error(
    `Context "hungAfterSeconds" must be a positive integer, got "${String(hungAfterSecondsContext)}".`,
  );
}
// Optional: -c bundlePythonDependencies=false skips the Docker-based pip bundling of the Python
// Lambda layers. Only for synth-only uses such as `make emulator.synth`; never deploy the result.
const bundlePythonDependencies = app.node.tryGetContext("bundlePythonDependencies") !== "false";

new AiDiplomacyStage(app, namespace, {
  env,
  namespace,
  retain,
  webDomainName,
  externalProviders,
  hungAfterSeconds,
  bundlePythonDependencies,
});

// Lets IAM policies scope access by aws:ResourceTag for resources whose CDK-generated
// name doesn't include the stack name (e.g. Step Functions state machines).
Tags.of(app).add("Application", "ai-diplomacy");

new AwsSolutionsChecks(app, { verbose: true });
