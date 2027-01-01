import { CfnOutput, Duration, RemovalPolicy, Size } from "aws-cdk-lib";
import * as apigateway from "aws-cdk-lib/aws-apigateway";
import * as cognito from "aws-cdk-lib/aws-cognito";
import * as dynamodb from "aws-cdk-lib/aws-dynamodb";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as logs from "aws-cdk-lib/aws-logs";
import { PythonLayerVersion } from "@aws-cdk/aws-lambda-python-alpha";
import * as ssm from "aws-cdk-lib/aws-ssm";
import * as sfn from "aws-cdk-lib/aws-stepfunctions";
import { Construct } from "constructs";
import { join } from "node:path";

import { REPO_CODE_ASSET_EXCLUDES, StageStack, StageStackProps } from "./stage-stack";

// Lambda CPU scales with memory; the replay readers deserialize hundreds of DynamoDB items per call
// and are CPU-bound at the 128 MB default.
const REPLAY_READ_MEMORY_MB = 1024;

export interface ApiStackProps extends StageStackProps {
  readonly bundlePythonDependencies?: boolean;
  readonly defaultGameConfigParameter: ssm.IStringParameter;
  readonly framesTable: dynamodb.ITable;
  readonly gamesTable: dynamodb.ITable;
  readonly gameStateMachine: sfn.IStateMachine;
  // Provider names only (never ARNs or secrets); the API reports/validates them for /config and
  // POST /games.
  readonly enabledExternalProviders?: readonly string[];
  readonly hungAfterSeconds?: number;
  readonly webOriginUrl: string;
}

export class ApiStack extends StageStack {
  public readonly api: apigateway.RestApi;
  public readonly userPool: cognito.UserPool;
  public readonly userPoolClient: cognito.UserPoolClient;
  public readonly gameCreatorsGroup: cognito.UserPoolGroup;
  public readonly gameViewersGroup: cognito.UserPoolGroup;

  public constructor(scope: Construct, id: string, props: ApiStackProps) {
    super(scope, id, props);

    const layerEntry = join(__dirname, "../../lib/api/layer");
    const validationDependencies = props.bundlePythonDependencies
      ? new PythonLayerVersion(this, "ValidationDependencies", {
          entry: layerEntry,
          compatibleRuntimes: [lambda.Runtime.PYTHON_3_14],
        })
      : new lambda.LayerVersion(this, "ValidationDependencies", {
          code: lambda.Code.fromAsset(layerEntry),
          compatibleRuntimes: [lambda.Runtime.PYTHON_3_14],
        });

    const codeAsset = lambda.Code.fromAsset(join(__dirname, "../../lib"), {
      exclude: REPO_CODE_ASSET_EXCLUDES,
    });
    const allowedOrigins = [props.webOriginUrl, "http://localhost:5173"];
    const enabledExternalProviders = [...(props.enabledExternalProviders ?? [])].sort().join(",");
    const pythonFunction = (
      name: string,
      handler: string,
      tracing: lambda.Tracing = lambda.Tracing.PASS_THROUGH,
      memorySize?: number,
    ): lambda.Function =>
      new lambda.Function(this, name, {
        runtime: lambda.Runtime.PYTHON_3_14,
        handler,
        code: codeAsset,
        layers: [validationDependencies],
        timeout: Duration.seconds(30),
        memorySize,
        tracing,
        // Lambda-proxy integration responses bypass API Gateway's CORS config entirely, so each
        // handler echoes its own Access-Control-Allow-Origin via lib/api/cors.py using this list.
        environment: { ALLOWED_ORIGINS: allowedOrigins.join(",") },
        // Explicit LogGroup (not the Lambda service's implicit one) so it inherits the stack's
        // "Application" tag and the developer IAM policy's tag-conditioned logs:* grant applies.
        logGroup: new logs.LogGroup(this, `${name}Logs`, {
          retention: logs.RetentionDays.ONE_WEEK,
        }),
      });

    const createGame = pythonFunction(
      "CreateGame",
      "api.create_game.lambda_handler",
      lambda.Tracing.ACTIVE,
    );
    createGame.addEnvironment(
      "DEFAULT_GAME_CONFIG_PARAMETER_NAME",
      props.defaultGameConfigParameter.parameterName,
    );
    createGame.addEnvironment("GAMES_TABLE_NAME", props.gamesTable.tableName);
    createGame.addEnvironment("STATE_MACHINE_ARN", props.gameStateMachine.stateMachineArn);
    createGame.addEnvironment("ENABLED_EXTERNAL_PROVIDERS", enabledExternalProviders);
    props.defaultGameConfigParameter.grantRead(createGame);
    props.gamesTable.grantWriteData(createGame);
    props.gameStateMachine.grantStartExecution(createGame);

    const getConfig = pythonFunction("GetConfig", "api.get_config.lambda_handler");
    getConfig.addEnvironment(
      "DEFAULT_GAME_CONFIG_PARAMETER_NAME",
      props.defaultGameConfigParameter.parameterName,
    );
    props.defaultGameConfigParameter.grantRead(getConfig);
    getConfig.addEnvironment("ENABLED_EXTERNAL_PROVIDERS", enabledExternalProviders);

    // Every handler that reconciles a game's status shares one HUNG threshold; unset keeps the
    // Lambda's own default.
    const addHungThreshold = (handler: lambda.Function): void => {
      if (props.hungAfterSeconds !== undefined) {
        handler.addEnvironment("HUNG_AFTER_SECONDS", String(props.hungAfterSeconds));
      }
    };

    const listGames = pythonFunction("ListGames", "api.list_games.lambda_handler");
    listGames.addEnvironment("GAMES_TABLE_NAME", props.gamesTable.tableName);
    listGames.addEnvironment("FRAMES_TABLE_NAME", props.framesTable.tableName);
    listGames.addEnvironment("STATE_MACHINE_ARN", props.gameStateMachine.stateMachineArn);
    addHungThreshold(listGames);
    props.gamesTable.grantReadWriteData(listGames);
    props.framesTable.grantReadData(listGames);
    props.gameStateMachine.grantRead(listGames);

    const getGame = pythonFunction(
      "GetGame",
      "api.get_game.lambda_handler",
      lambda.Tracing.PASS_THROUGH,
      REPLAY_READ_MEMORY_MB,
    );
    getGame.addEnvironment("GAMES_TABLE_NAME", props.gamesTable.tableName);
    getGame.addEnvironment("FRAMES_TABLE_NAME", props.framesTable.tableName);
    getGame.addEnvironment("STATE_MACHINE_ARN", props.gameStateMachine.stateMachineArn);
    addHungThreshold(getGame);
    props.gamesTable.grantReadWriteData(getGame);
    props.framesTable.grantReadData(getGame);
    props.gameStateMachine.grantRead(getGame);

    const getFrames = pythonFunction(
      "GetFrames",
      "api.get_frames.lambda_handler",
      lambda.Tracing.PASS_THROUGH,
      REPLAY_READ_MEMORY_MB,
    );
    getFrames.addEnvironment("FRAMES_TABLE_NAME", props.framesTable.tableName);
    props.framesTable.grantReadData(getFrames);

    const abortGame = pythonFunction("AbortGame", "api.abort_game.lambda_handler");
    abortGame.addEnvironment("GAMES_TABLE_NAME", props.gamesTable.tableName);
    abortGame.addEnvironment("FRAMES_TABLE_NAME", props.framesTable.tableName);
    abortGame.addEnvironment("STATE_MACHINE_ARN", props.gameStateMachine.stateMachineArn);
    addHungThreshold(abortGame);
    props.gamesTable.grantReadWriteData(abortGame);
    // Reads the frames to dedupe the terminal frame and to compute the final stats.
    props.framesTable.grantReadWriteData(abortGame);
    props.gameStateMachine.grantRead(abortGame);
    props.gameStateMachine.grantExecution(abortGame, "states:StopExecution");

    const deleteGame = pythonFunction("DeleteGame", "api.delete_game.lambda_handler");
    deleteGame.addEnvironment("GAMES_TABLE_NAME", props.gamesTable.tableName);
    deleteGame.addEnvironment("FRAMES_TABLE_NAME", props.framesTable.tableName);
    deleteGame.addEnvironment("STATE_MACHINE_ARN", props.gameStateMachine.stateMachineArn);
    addHungThreshold(deleteGame);
    props.gamesTable.grantReadWriteData(deleteGame);
    props.framesTable.grantReadWriteData(deleteGame);
    props.gameStateMachine.grantRead(deleteGame);
    props.gameStateMachine.grantExecution(deleteGame, "states:StopExecution");

    // Admin-created users only (no self-signup) — appropriate for an internal demo (§9).
    this.userPool = new cognito.UserPool(this, "UserPool", {
      userPoolName: `ai-diplomacy-${props.namespace}`,
      selfSignUpEnabled: false,
      signInAliases: { email: true },
      passwordPolicy: {
        minLength: 12,
        requireLowercase: true,
        requireUppercase: true,
        requireDigits: true,
        requireSymbols: true,
      },
      removalPolicy: props.retain ? RemovalPolicy.RETAIN : RemovalPolicy.DESTROY,
    });
    // Exactly two application groups (issue 118): creators can create/abort/delete; viewers
    // can read. Authorization is enforced server-side from the `cognito:groups` claim —
    // see lib/api/authz.py. Users in neither group are denied application access.
    //
    // Note: `groupName` is the actual Cognito group name that appears in the user's
    // `cognito:groups` claim; the construct id is only used for the logical ID. We set
    // both to the same stable value so the API (`lib/api/authz.py`) and SPA
    // (`web/src/auth.ts`) match on predictable names instead of auto-generated ones.
    this.gameCreatorsGroup = this.userPool.addGroup("GameCreators", {
      groupName: "GameCreators",
      description: "Can create, abort, and delete games; also has read access.",
    });
    this.gameViewersGroup = this.userPool.addGroup("GameViewers", {
      groupName: "GameViewers",
      description: "Read-only access to games, replays, and scoreboards.",
    });
    const userPoolDomain = this.userPool.addDomain("UserPoolDomain", {
      cognitoDomain: { domainPrefix: `ai-diplomacy-${props.namespace}-${this.account}` },
    });
    this.userPoolClient = this.userPool.addClient("SpaClient", {
      generateSecret: false,
      oAuth: {
        flows: { authorizationCodeGrant: true },
        scopes: [cognito.OAuthScope.OPENID, cognito.OAuthScope.EMAIL],
        callbackUrls: [props.webOriginUrl, "http://localhost:5173"],
        logoutUrls: [props.webOriginUrl, "http://localhost:5173"],
      },
    });

    const authorizer = new apigateway.CognitoUserPoolsAuthorizer(this, "Authorizer", {
      cognitoUserPools: [this.userPool],
    });

    const accessLogGroup = new logs.LogGroup(this, "ApiAccessLogs", {
      retention: logs.RetentionDays.ONE_WEEK,
      removalPolicy: props.retain ? RemovalPolicy.RETAIN : RemovalPolicy.DESTROY,
    });

    this.api = new apigateway.RestApi(this, "RestApi", {
      restApiName: `ai-diplomacy-${props.namespace}`,
      deployOptions: {
        stageName: props.namespace,
        tracingEnabled: true,
        accessLogDestination: new apigateway.LogGroupLogDestination(accessLogGroup),
        accessLogFormat: apigateway.AccessLogFormat.jsonWithStandardFields(),
        loggingLevel: apigateway.MethodLoggingLevel.ERROR,
      },
      // Replay pages are large, repetitive JSON (about 5x smaller gzipped).
      minCompressionSize: Size.bytes(1024),
      defaultCorsPreflightOptions: {
        allowOrigins: allowedOrigins,
        allowMethods: apigateway.Cors.ALL_METHODS,
        allowHeaders: [...apigateway.Cors.DEFAULT_HEADERS, "Authorization", "X-Amzn-Trace-Id"],
        allowCredentials: true,
      },
    });

    const authOptions: apigateway.MethodOptions = {
      authorizer,
      authorizationType: apigateway.AuthorizationType.COGNITO,
      requestValidator: this.api.addRequestValidator("RequestValidator", {
        validateRequestBody: true,
        validateRequestParameters: true,
      }),
    };

    // API Gateway's built-in Gateway Responses (401 UNAUTHORIZED, 403 ACCESS_DENIED, etc.) skip
    // defaultCorsPreflightOptions entirely, so an expired/missing token surfaces in the browser as
    // an opaque CORS error instead of the real auth failure. Echo the request's Origin back so
    // both the deployed webOriginUrl and localhost dev keep working.
    const corsGatewayResponseHeaders = {
      "Access-Control-Allow-Origin": "method.request.header.origin",
      "Access-Control-Allow-Headers":
        "'Content-Type,X-Amz-Date,Authorization,X-Api-Key,X-Amz-Security-Token,X-Amz-User-Agent,X-Amzn-Trace-Id'",
    };
    this.api.addGatewayResponse("Default4xx", {
      type: apigateway.ResponseType.DEFAULT_4XX,
      responseHeaders: corsGatewayResponseHeaders,
    });
    this.api.addGatewayResponse("Default5xx", {
      type: apigateway.ResponseType.DEFAULT_5XX,
      responseHeaders: corsGatewayResponseHeaders,
    });

    const config = this.api.root.addResource("config");
    config.addMethod("GET", new apigateway.LambdaIntegration(getConfig), authOptions);

    const games = this.api.root.addResource("games");
    games.addMethod("POST", new apigateway.LambdaIntegration(createGame), authOptions);
    games.addMethod("GET", new apigateway.LambdaIntegration(listGames), authOptions);

    const game = games.addResource("{gameId}");
    game.addMethod("GET", new apigateway.LambdaIntegration(getGame), authOptions);
    game.addMethod("DELETE", new apigateway.LambdaIntegration(deleteGame), authOptions);

    const frames = game.addResource("frames");
    frames.addMethod("GET", new apigateway.LambdaIntegration(getFrames), authOptions);

    const abort = game.addResource("abort");
    abort.addMethod("POST", new apigateway.LambdaIntegration(abortGame), authOptions);

    new CfnOutput(this, "ApiUrl", { value: this.api.url });
    new CfnOutput(this, "UserPoolId", { value: this.userPool.userPoolId });
    new CfnOutput(this, "UserPoolClientId", { value: this.userPoolClient.userPoolClientId });
    new CfnOutput(this, "UserPoolDomainUrl", {
      value: `https://${userPoolDomain.domainName}.auth.${this.region}.amazoncognito.com`,
    });
  }
}
