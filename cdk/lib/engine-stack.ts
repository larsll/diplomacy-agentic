import * as lambda from "aws-cdk-lib/aws-lambda";
import * as logs from "aws-cdk-lib/aws-logs";
import { Construct } from "constructs";
import { join } from "node:path";

import { StageStack, StageStackProps } from "./stage-stack";

export class EngineStack extends StageStack {
  public readonly engineFunction: lambda.DockerImageFunction;

  public constructor(scope: Construct, id: string, props: StageStackProps) {
    super(scope, id, props);

    this.engineFunction = new lambda.DockerImageFunction(this, "Engine", {
      code: lambda.DockerImageCode.fromImageAsset(join(__dirname, "../../engine")),
      // Explicit LogGroup (not the Lambda service's implicit one) so it inherits the stack's
      // "Application" tag and the developer IAM policy's tag-conditioned logs:* grant applies.
      logGroup: new logs.LogGroup(this, "EngineLogs", { retention: logs.RetentionDays.ONE_WEEK }),
    });
  }
}
