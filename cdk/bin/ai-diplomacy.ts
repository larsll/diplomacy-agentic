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
// Optional: opt-in external model providers whose API keys already live in Secrets Manager, e.g.
//   -c externalProviders='{"ollama-cloud":{"secretArn":"arn:aws:secretsmanager:<region>:<account>:secret:<name>-<suffix>"}}'
// Each binding takes only `secretArn` (complete ARN) and optional `kmsKeyArn`; key values are never
// accepted here and are fetched by the runtime role from Secrets Manager at invocation time.
const externalProviders = parseExternalProvidersContext(
  app.node.tryGetContext("externalProviders"),
);

new AiDiplomacyStage(app, namespace, { env, namespace, retain, webDomainName, externalProviders });

// Lets IAM policies scope access by aws:ResourceTag for resources whose CDK-generated
// name doesn't include the stack name (e.g. Step Functions state machines).
Tags.of(app).add("Application", "ai-diplomacy");

new AwsSolutionsChecks(app, { verbose: true });
