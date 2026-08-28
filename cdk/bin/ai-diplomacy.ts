#!/usr/bin/env node
import { App, Tags } from "aws-cdk-lib";
import { AwsSolutionsChecks } from "cdk-nag";

import { AiDiplomacyStage } from "../lib/application-stage";

const app = new App();
const env = {
  account: process.env.CDK_DEFAULT_ACCOUNT,
  region: "eu-central-1",
};

new AiDiplomacyStage(app, "dev", { env, stageName: "dev" });
new AiDiplomacyStage(app, "demo", { env, stageName: "demo" });

// Lets IAM policies scope access by aws:ResourceTag for resources whose CDK-generated
// name doesn't include the stack name (e.g. Step Functions state machines).
Tags.of(app).add("Application", "ai-diplomacy");

new AwsSolutionsChecks(app, { verbose: true });
