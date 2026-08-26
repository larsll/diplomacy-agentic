import { readFileSync } from "node:fs";
import { join } from "node:path";

import { Stack } from "aws-cdk-lib";
import * as iam from "aws-cdk-lib/aws-iam";
import * as lambda from "aws-cdk-lib/aws-lambda";
import { Construct } from "constructs";

import { StageStack, StageStackProps } from "./stage-stack";

export class AgentStack extends StageStack {
  public constructor(scope: Construct, id: string, props: StageStackProps) {
    super(scope, id, props);

    const catalog = JSON.parse(
      readFileSync(join(__dirname, "../../config/model-catalog.json"), "utf8"),
    ) as { modelId: string }[];
    const adapter = new lambda.Function(this, "ModelAdapter", {
      runtime: lambda.Runtime.PYTHON_3_14,
      handler: "agents.handler.lambda_handler",
      code: lambda.Code.fromAsset(join(__dirname, "../.."), {
        exclude: [".git/**", ".venv/**", "cdk/**", "engine/**"],
      }),
    });
    adapter.addToRolePolicy(
      new iam.PolicyStatement({
        actions: ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
        resources: catalog.map(
          ({ modelId }) =>
            `arn:${Stack.of(this).partition}:bedrock:${Stack.of(this).region}::foundation-model/${modelId}`,
        ),
      }),
    );
  }
}
