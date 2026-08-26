import * as dynamodb from "aws-cdk-lib/aws-dynamodb";
import * as sfn from "aws-cdk-lib/aws-stepfunctions";
import * as sfnTasks from "aws-cdk-lib/aws-stepfunctions-tasks";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as logs from "aws-cdk-lib/aws-logs";
import { Construct } from "constructs";

import { StageStack, StageStackProps } from "./stage-stack";

export interface OrchestrationStackProps extends StageStackProps {
  readonly engineFunction: lambda.IFunction;
  readonly framesTable: dynamodb.ITable;
  readonly franceHarnessArn: string;
  readonly harnessBridge: lambda.IFunction;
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
    const frameWriter = new lambda.Function(this, "FrameWriter", {
      runtime: lambda.Runtime.PYTHON_3_14,
      handler: "orchestration.frame_writer.lambda_handler",
      code: lambda.Code.fromAsset(`${__dirname}/../..`, {
        exclude: [".git/**", ".venv/**", "cdk/**", "engine/**"],
      }),
      environment: {
        FRAMES_TABLE_NAME: props.framesTable.tableName,
      },
    });
    props.framesTable.grantWriteData(frameWriter);
    const writeInitialBoardState = new sfnTasks.LambdaInvoke(this, "WriteInitialBoardState", {
      lambdaFunction: frameWriter,
      payload: sfn.TaskInput.fromObject({
        "gameId.$": "$.gameId",
        frame: {
          sk: "FRAME#00001",
          type: "BOARD_STATE",
          "phase.$": "$.gameState.phase",
          "timestamp.$": "$$.State.EnteredTime",
          "payload.$": "$.gameState",
        },
      }),
      payloadResponseOnly: true,
      resultPath: sfn.JsonPath.DISCARD,
    });
    const invokeFranceHarness = new sfnTasks.LambdaInvoke(this, "InvokeFranceHarness", {
      lambdaFunction: props.harnessBridge,
      payload: sfn.TaskInput.fromObject({
        harnessArn: props.franceHarnessArn,
        "gameId.$": "$.gameId",
        power: "FRANCE",
        "gameState.$": "$.gameState",
      }),
      payloadResponseOnly: true,
      resultPath: "$.franceTurn",
      taskTimeout: sfn.Timeout.at("$.config.timing.modelCallTimeoutSeconds"),
    });
    const executionLogGroup = new logs.LogGroup(this, "GameStateMachineLogs", {
      retention: logs.RetentionDays.ONE_WEEK,
      removalPolicy: undefined,
    });
    this.gameStateMachine = new sfn.StateMachine(this, "GameStateMachine", {
      definitionBody: sfn.DefinitionBody.fromChainable(
        initializeBoard.next(writeInitialBoardState).next(invokeFranceHarness),
      ),
      tracingEnabled: true,
      logs: {
        destination: executionLogGroup,
        level: sfn.LogLevel.ALL,
        includeExecutionData: true,
      },
    });
  }
}
