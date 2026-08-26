import * as sfn from "aws-cdk-lib/aws-stepfunctions";
import { Construct } from "constructs";

import { StageStack, StageStackProps } from "./stage-stack";

export class OrchestrationStack extends StageStack {
  public readonly gameStateMachine: sfn.StateMachine;

  public constructor(scope: Construct, id: string, props: StageStackProps) {
    super(scope, id, props);

    this.gameStateMachine = new sfn.StateMachine(this, "GameStateMachine", {
      definitionBody: sfn.DefinitionBody.fromChainable(new sfn.Pass(this, "GameWorkflowComplete")),
    });
  }
}
