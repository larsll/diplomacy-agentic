#!/usr/bin/env node
import { App } from "aws-cdk-lib";
import { AwsSolutionsChecks } from "cdk-nag";

import { AiDiplomacyStage } from "../lib/application-stage";

const app = new App();
const env = {
  account: process.env.CDK_DEFAULT_ACCOUNT,
  region: "eu-central-1",
};

new AiDiplomacyStage(app, "dev", { env, stageName: "dev" });
new AiDiplomacyStage(app, "demo", { env, stageName: "demo" });

new AwsSolutionsChecks(app, { verbose: true });
