import { Duration } from "aws-cdk-lib";
import * as dynamodb from "aws-cdk-lib/aws-dynamodb";
import * as lambda from "aws-cdk-lib/aws-lambda";
import { PythonLayerVersion } from "@aws-cdk/aws-lambda-python-alpha";
import * as ssm from "aws-cdk-lib/aws-ssm";
import * as sfn from "aws-cdk-lib/aws-stepfunctions";
import { Construct } from "constructs";
import { join } from "node:path";

import { StageStack, StageStackProps } from "./stage-stack";

export interface ApiStackProps extends StageStackProps {
  readonly bundlePythonDependencies?: boolean;
  readonly defaultGameConfigParameter: ssm.IStringParameter;
  readonly gamesTable: dynamodb.ITable;
  readonly gameStateMachine: sfn.IStateMachine;
}

export class ApiStack extends StageStack {
  public constructor(scope: Construct, id: string, props: ApiStackProps) {
    super(scope, id, props);

    const layerEntry = join(__dirname, "../../api/layer");
    const validationDependencies = props.bundlePythonDependencies
      ? new PythonLayerVersion(this, "ValidationDependencies", {
          entry: layerEntry,
          compatibleRuntimes: [lambda.Runtime.PYTHON_3_14],
        })
      : new lambda.LayerVersion(this, "ValidationDependencies", {
          code: lambda.Code.fromAsset(layerEntry),
          compatibleRuntimes: [lambda.Runtime.PYTHON_3_14],
        });
    const createGame = new lambda.Function(this, "CreateGame", {
      runtime: lambda.Runtime.PYTHON_3_14,
      handler: "api.create_game.lambda_handler",
      code: lambda.Code.fromAsset(join(__dirname, "../.."), {
        exclude: [".git/**", ".venv/**", "cdk/**", "engine/**"],
      }),
      layers: [validationDependencies],
      timeout: Duration.seconds(30),
      environment: {
        DEFAULT_GAME_CONFIG_PARAMETER_NAME: props.defaultGameConfigParameter.parameterName,
        GAMES_TABLE_NAME: props.gamesTable.tableName,
        STATE_MACHINE_ARN: props.gameStateMachine.stateMachineArn,
      },
    });

    props.defaultGameConfigParameter.grantRead(createGame);
    props.gamesTable.grantWriteData(createGame);
    props.gameStateMachine.grantStartExecution(createGame);
  }
}
