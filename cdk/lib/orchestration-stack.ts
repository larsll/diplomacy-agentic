import * as sfn from "aws-cdk-lib/aws-stepfunctions";
import * as sfnTasks from "aws-cdk-lib/aws-stepfunctions-tasks";
import * as lambda from "aws-cdk-lib/aws-lambda";
import { Construct } from "constructs";

import { StageStack, StageStackProps } from "./stage-stack";

export interface OrchestrationStackProps extends StageStackProps {
  readonly engineFunction: lambda.IFunction;
}

export class OrchestrationStack extends StageStack {
  public readonly gameStateMachine: sfn.StateMachine;

  public constructor(scope: Construct, id: string, props: OrchestrationStackProps) {
    super(scope, id, props);

    const initializeBoard = new sfnTasks.LambdaInvoke(this, "InitializeBoard", {
      lambdaFunction: props.engineFunction,
      payload: sfn.TaskInput.fromObject({ action: "initialize" }),
      payloadResponseOnly: true,
      resultPath: "$.gameState",
    });
    this.gameStateMachine = new sfn.StateMachine(this, "GameStateMachine", {
      definitionBody: sfn.DefinitionBody.fromChainable(initializeBoard),
    });
  }
}
