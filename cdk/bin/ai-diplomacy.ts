#!/usr/bin/env node
import { App, Tags } from "aws-cdk-lib";
import { AwsSolutionsChecks } from "cdk-nag";

import { AiDiplomacyStage } from "../lib/application-stage";

const app = new App();
const env = {
  account: process.env.CDK_DEFAULT_ACCOUNT,
  region: "eu-central-1",
};

// Required: -c namespace=<name>, e.g. `npx cdk deploy --all -c namespace=dev`.
// Optional: -c retain=true keeps stateful resources (S3 bucket, Cognito user pool) on stack
// deletion; use it for persistent deployments (e.g. the "demo" namespace).
const namespace = app.node.tryGetContext("namespace") as string | undefined;
if (!namespace) {
  throw new Error(
    'Missing required context "namespace". Pass it with -c namespace=<name>, ' +
      'e.g. "npx cdk deploy --all -c namespace=dev".',
  );
}
const retain = app.node.tryGetContext("retain") === "true";
const webCertificateArn = app.node.tryGetContext("webCertificateArn") as string | undefined;
const webDomainName = app.node.tryGetContext("webDomainName") as string | undefined;
const webHostedZoneId = app.node.tryGetContext("webHostedZoneId") as string | undefined;
const webHostedZoneName = app.node.tryGetContext("webHostedZoneName") as string | undefined;
const hasAnyWebDomainContext = Boolean(
  webCertificateArn || webDomainName || webHostedZoneId || webHostedZoneName,
);
if (
  hasAnyWebDomainContext &&
  !(webCertificateArn && webDomainName && webHostedZoneId && webHostedZoneName)
) {
  throw new Error(
    "Custom web domain requires all context values: -c webCertificateArn=... -c webDomainName=... -c webHostedZoneId=... -c webHostedZoneName=...",
  );
}
const webCustomDomain =
  webCertificateArn && webDomainName && webHostedZoneId && webHostedZoneName
    ? {
        certificateArn: webCertificateArn,
        domainName: webDomainName,
        hostedZoneId: webHostedZoneId,
        hostedZoneName: webHostedZoneName,
      }
    : undefined;

new AiDiplomacyStage(app, namespace, { env, namespace, retain, webCustomDomain });

// Lets IAM policies scope access by aws:ResourceTag for resources whose CDK-generated
// name doesn't include the stack name (e.g. Step Functions state machines).
Tags.of(app).add("Application", "ai-diplomacy");

new AwsSolutionsChecks(app, { verbose: true });
