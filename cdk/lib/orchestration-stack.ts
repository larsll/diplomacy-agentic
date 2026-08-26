import * as dynamodb from "aws-cdk-lib/aws-dynamodb";
import * as sfn from "aws-cdk-lib/aws-stepfunctions";
import * as sfnTasks from "aws-cdk-lib/aws-stepfunctions-tasks";
import * as lambda from "aws-cdk-lib/aws-lambda";
import { Construct } from "constructs";

import { StageStack, StageStackProps } from "./stage-stack";

export interface OrchestrationStackProps extends StageStackProps {
  readonly engineFunction: lambda.IFunction;
  readonly framesTable: dynamodb.ITable;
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
    const writeInitialBoardState = new sfnTasks.DynamoPutItem(this, "WriteInitialBoardState", {
      table: props.framesTable,
      conditionExpression: "attribute_not_exists(PK) AND attribute_not_exists(SK)",
      item: {
        PK: sfnTasks.DynamoAttributeValue.fromString(
          sfn.JsonPath.format("GAME#{}", sfn.JsonPath.stringAt("$.gameId")),
        ),
        SK: sfnTasks.DynamoAttributeValue.fromString("FRAME#00001"),
        type: sfnTasks.DynamoAttributeValue.fromString("BOARD_STATE"),
        phase: sfnTasks.DynamoAttributeValue.fromString(sfn.JsonPath.stringAt("$.gameState.phase")),
        timestamp: sfnTasks.DynamoAttributeValue.fromString(
          sfn.JsonPath.stringAt("$$.State.EnteredTime"),
        ),
        payload: sfnTasks.DynamoAttributeValue.mapFromJsonPath("$.gameState"),
      },
      resultPath: sfn.JsonPath.DISCARD,
    });
    this.gameStateMachine = new sfn.StateMachine(this, "GameStateMachine", {
      definitionBody: sfn.DefinitionBody.fromChainable(
        initializeBoard.next(writeInitialBoardState),
      ),
    });
  }
}
