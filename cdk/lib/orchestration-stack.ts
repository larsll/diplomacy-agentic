import { Duration } from "aws-cdk-lib";
import { join } from "node:path";
import * as dynamodb from "aws-cdk-lib/aws-dynamodb";
import * as iam from "aws-cdk-lib/aws-iam";
import * as sfn from "aws-cdk-lib/aws-stepfunctions";
import * as sfnTasks from "aws-cdk-lib/aws-stepfunctions-tasks";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as logs from "aws-cdk-lib/aws-logs";
import { PythonLayerVersion } from "@aws-cdk/aws-lambda-python-alpha";
import { Construct } from "constructs";

import { REPO_CODE_ASSET_EXCLUDES, StageStack, StageStackProps } from "./stage-stack";

// Every agent turn Lambda retries a throttled/unavailable model this many times before the state's
// Catch writes the TIMEOUT DEGRADED_EVENT, so the Catch can report how many attempts failed. Keep
// in step with THROTTLING_RETRY_ATTEMPTS in lib/agents/harness_bridge/client.py.
const THROTTLING_RETRY_ATTEMPTS = 4;

// A turn Lambda retries a throttled model itself (lib/agents/harness_bridge/client.py: 4 retries,
// 2s then doubling backoff), so every failed call is counted in the frame's tokenUsage. The
// budget covers up to five throttled calls (each up to the 90s model-call deadline), the 30s of
// backoff, and the final successful call. The Step Functions task timeout leaves margin over it.
const TURN_LAMBDA_TIMEOUT = Duration.seconds(600);
const TURN_TASK_TIMEOUT = sfn.Timeout.duration(Duration.seconds(620));

// Telemetry for the Catch-written DEGRADED_EVENT: the Lambda raised before it could write an
// outcome frame, so the frame writer attaches `tokenUsage` from this instead. The Narrator state
// has no per-power `modelId`/`provider` (its runtime gets its provider from its own environment).
const infraFailureTelemetry = (withModelId = true) => ({
  "errorType.$": "$.error.Error",
  ...(withModelId ? { "modelId.$": "$.modelId", "provider.$": "$.provider" } : {}),
  retryAttempts: THROTTLING_RETRY_ATTEMPTS,
});

export interface OrchestrationStackProps extends StageStackProps {
  readonly bundlePythonDependencies?: boolean;
  readonly engineFunction: lambda.IFunction;
  readonly framesTable: dynamodb.ITable;
  readonly gamesTable: dynamodb.ITable;
  readonly runtimeArns: Readonly<Record<string, string>>;
  readonly narratorRuntimeArn: string;
}

export class OrchestrationStack extends StageStack {
  public readonly gameStateMachine: sfn.StateMachine;

  public constructor(scope: Construct, id: string, props: OrchestrationStackProps) {
    super(scope, id, props);
    const defaultEndpointArn = (runtimeArn: string): string =>
      `${runtimeArn}/runtime-endpoint/DEFAULT`;
    const runtimeInvocationResources = (runtimeArns: readonly string[]): string[] =>
      runtimeArns.flatMap((runtimeArn) => [runtimeArn, defaultEndpointArn(runtimeArn)]);
    const powerRuntimeInvocationResources = runtimeInvocationResources(
      Object.values(props.runtimeArns),
    );
    const allRuntimeInvocationResources = runtimeInvocationResources([
      ...Object.values(props.runtimeArns),
      props.narratorRuntimeArn,
    ]);

    // Shared across every Lambda below: fromAsset/PythonLayerVersion fingerprint their source
    // tree on every call, so computing these once (instead of per-Lambda) avoids redundantly
    // re-walking the repo and re-bundling the identical agents/layer dependencies 6+ times.
    const repoCode = lambda.Code.fromAsset(join(__dirname, "../../lib"), {
      exclude: REPO_CODE_ASSET_EXCLUDES,
    });
    const agentsLayer =
      (props.bundlePythonDependencies ?? true)
        ? new PythonLayerVersion(this, "AgentsDependencies", {
            entry: join(__dirname, "../../lib/agents/layer"),
            compatibleRuntimes: [lambda.Runtime.PYTHON_3_14],
          })
        : new lambda.LayerVersion(this, "AgentsDependencies", {
            code: lambda.Code.fromAsset(join(__dirname, "../../lib/agents/layer")),
            compatibleRuntimes: [lambda.Runtime.PYTHON_3_14],
          });

    const initializeBoard = new sfnTasks.LambdaInvoke(this, "InitializeBoard", {
      lambdaFunction: props.engineFunction,
      payload: sfn.TaskInput.fromObject({ action: "initialize" }),
      payloadResponseOnly: true,
      resultPath: "$.gameState",
    });
    const frameWriter = new lambda.Function(this, "FrameWriter", {
      runtime: lambda.Runtime.PYTHON_3_14,
      handler: "orchestration.frame_writer.lambda_handler",
      timeout: Duration.seconds(30),
      code: repoCode,
      environment: {
        FRAMES_TABLE_NAME: props.framesTable.tableName,
        GAMES_TABLE_NAME: props.gamesTable.tableName,
      },
      // Explicit LogGroup (not the Lambda service's implicit one) so it inherits the stack's
      // "Application" tag and the developer IAM policy's tag-conditioned logs:* grant applies.
      logGroup: new logs.LogGroup(this, "FrameWriterLogs", {
        retention: logs.RetentionDays.ONE_WEEK,
      }),
    });
    props.framesTable.grant(frameWriter, "dynamodb:BatchWriteItem");
    props.gamesTable.grant(frameWriter, "dynamodb:UpdateItem");
    const budgetStop = new lambda.Function(this, "BudgetStop", {
      runtime: lambda.Runtime.PYTHON_3_14,
      handler: "orchestration.budget_stop.lambda_handler",
      timeout: Duration.seconds(30),
      code: repoCode,
      environment: {
        FRAMES_TABLE_NAME: props.framesTable.tableName,
        GAMES_TABLE_NAME: props.gamesTable.tableName,
      },
      logGroup: new logs.LogGroup(this, "BudgetStopLogs", {
        retention: logs.RetentionDays.ONE_WEEK,
      }),
    });
    // finalize_game queries the game's frames to compute the stats block.
    props.framesTable.grant(budgetStop, "dynamodb:Query", "dynamodb:BatchWriteItem");
    props.gamesTable.grant(budgetStop, "dynamodb:GetItem", "dynamodb:UpdateItem");
    const immobilizedCheck = new lambda.Function(this, "ImmobilizedCheck", {
      runtime: lambda.Runtime.PYTHON_3_14,
      handler: "orchestration.immobilized_check.lambda_handler",
      timeout: Duration.seconds(30),
      code: repoCode,
      environment: {
        FRAMES_TABLE_NAME: props.framesTable.tableName,
        GAMES_TABLE_NAME: props.gamesTable.tableName,
      },
      logGroup: new logs.LogGroup(this, "ImmobilizedCheckLogs", {
        retention: logs.RetentionDays.ONE_WEEK,
      }),
    });
    // Reads the season's frames, and (like budget stop) writes the abort frame and finalizes stats.
    props.framesTable.grant(immobilizedCheck, "dynamodb:Query", "dynamodb:BatchWriteItem");
    props.gamesTable.grant(immobilizedCheck, "dynamodb:GetItem", "dynamodb:UpdateItem");
    const negotiationTurn = new lambda.Function(this, "NegotiationTurn", {
      runtime: lambda.Runtime.PYTHON_3_14,
      handler: "agents.harness_bridge.negotiation_turn_handler",
      code: repoCode,
      // Same pinned-boto3 layer as the Runtime client (agent-stack.ts) - the preinstalled runtime
      // boto3/botocore predates InvokeAgentRuntime's additionalParams/apiFormat fields.
      layers: [agentsLayer],
      timeout: TURN_LAMBDA_TIMEOUT,
      environment: {
        FRAMES_TABLE_NAME: props.framesTable.tableName,
        GAMES_TABLE_NAME: props.gamesTable.tableName,
      },
      logGroup: new logs.LogGroup(this, "NegotiationTurnLogs", {
        retention: logs.RetentionDays.ONE_WEEK,
      }),
    });
    props.framesTable.grant(negotiationTurn, "dynamodb:Query", "dynamodb:BatchWriteItem");
    props.gamesTable.grant(
      negotiationTurn,
      "dynamodb:UpdateItem",
      "dynamodb:PutItem",
      "dynamodb:TransactWriteItems",
    );
    negotiationTurn.addToRolePolicy(
      new iam.PolicyStatement({
        actions: ["bedrock-agentcore:InvokeAgentRuntime"],
        resources: allRuntimeInvocationResources,
      }),
    );
    const ordersTurn = new lambda.Function(this, "OrdersTurn", {
      runtime: lambda.Runtime.PYTHON_3_14,
      handler: "agents.harness_bridge.orders_turn_handler",
      code: repoCode,
      // Same pinned-boto3 layer as the Runtime client/NegotiationTurn - the preinstalled runtime
      // boto3/botocore predates InvokeAgentRuntime's additionalParams/apiFormat fields.
      layers: [agentsLayer],
      timeout: TURN_LAMBDA_TIMEOUT,
      environment: {
        FRAMES_TABLE_NAME: props.framesTable.tableName,
        GAMES_TABLE_NAME: props.gamesTable.tableName,
        ENGINE_FUNCTION_NAME: props.engineFunction.functionName,
      },
      logGroup: new logs.LogGroup(this, "OrdersTurnLogs", {
        retention: logs.RetentionDays.ONE_WEEK,
      }),
    });
    props.framesTable.grant(ordersTurn, "dynamodb:Query", "dynamodb:BatchWriteItem");
    props.gamesTable.grant(
      ordersTurn,
      "dynamodb:UpdateItem",
      "dynamodb:PutItem",
      "dynamodb:TransactWriteItems",
    );
    ordersTurn.addToRolePolicy(
      new iam.PolicyStatement({
        actions: ["bedrock-agentcore:InvokeAgentRuntime"],
        resources: allRuntimeInvocationResources,
      }),
    );
    props.engineFunction.grantInvoke(ordersTurn);
    const retreatsTurn = new lambda.Function(this, "RetreatsTurn", {
      runtime: lambda.Runtime.PYTHON_3_14,
      handler: "agents.harness_bridge.retreats_turn_handler",
      code: repoCode,
      layers: [agentsLayer],
      timeout: TURN_LAMBDA_TIMEOUT,
      environment: {
        FRAMES_TABLE_NAME: props.framesTable.tableName,
        GAMES_TABLE_NAME: props.gamesTable.tableName,
        ENGINE_FUNCTION_NAME: props.engineFunction.functionName,
      },
      logGroup: new logs.LogGroup(this, "RetreatsTurnLogs", {
        retention: logs.RetentionDays.ONE_WEEK,
      }),
    });
    props.framesTable.grant(retreatsTurn, "dynamodb:BatchWriteItem");
    props.gamesTable.grant(
      retreatsTurn,
      "dynamodb:UpdateItem",
      "dynamodb:PutItem",
      "dynamodb:TransactWriteItems",
    );
    retreatsTurn.addToRolePolicy(
      new iam.PolicyStatement({
        actions: ["bedrock-agentcore:InvokeAgentRuntime"],
        resources: allRuntimeInvocationResources,
      }),
    );
    props.engineFunction.grantInvoke(retreatsTurn);
    const buildsTurn = new lambda.Function(this, "BuildsTurn", {
      runtime: lambda.Runtime.PYTHON_3_14,
      handler: "agents.harness_bridge.builds_turn_handler",
      code: repoCode,
      layers: [agentsLayer],
      timeout: TURN_LAMBDA_TIMEOUT,
      environment: {
        FRAMES_TABLE_NAME: props.framesTable.tableName,
        GAMES_TABLE_NAME: props.gamesTable.tableName,
        ENGINE_FUNCTION_NAME: props.engineFunction.functionName,
      },
      logGroup: new logs.LogGroup(this, "BuildsTurnLogs", {
        retention: logs.RetentionDays.ONE_WEEK,
      }),
    });
    props.framesTable.grant(buildsTurn, "dynamodb:Query", "dynamodb:BatchWriteItem");
    props.gamesTable.grant(
      buildsTurn,
      "dynamodb:UpdateItem",
      "dynamodb:PutItem",
      "dynamodb:TransactWriteItems",
    );
    buildsTurn.addToRolePolicy(
      new iam.PolicyStatement({
        actions: ["bedrock-agentcore:InvokeAgentRuntime"],
        resources: allRuntimeInvocationResources,
      }),
    );
    props.engineFunction.grantInvoke(buildsTurn);
    const narratorTurn = new lambda.Function(this, "NarratorTurn", {
      runtime: lambda.Runtime.PYTHON_3_14,
      handler: "agents.harness_bridge.narrator_turn_handler",
      code: repoCode,
      // Same pinned-boto3 layer as the Runtime client/NegotiationTurn - the preinstalled runtime
      // boto3/botocore predates InvokeAgentRuntime's additionalParams/apiFormat fields.
      layers: [agentsLayer],
      timeout: TURN_LAMBDA_TIMEOUT,
      environment: {
        FRAMES_TABLE_NAME: props.framesTable.tableName,
        GAMES_TABLE_NAME: props.gamesTable.tableName,
      },
      logGroup: new logs.LogGroup(this, "NarratorTurnLogs", {
        retention: logs.RetentionDays.ONE_WEEK,
      }),
    });
    props.framesTable.grant(narratorTurn, "dynamodb:BatchWriteItem");
    props.gamesTable.grant(
      narratorTurn,
      "dynamodb:UpdateItem",
      "dynamodb:PutItem",
      "dynamodb:TransactWriteItems",
    );
    narratorTurn.addToRolePolicy(
      new iam.PolicyStatement({
        actions: ["bedrock-agentcore:InvokeAgentRuntime"],
        resources: runtimeInvocationResources([props.narratorRuntimeArn]),
      }),
    );
    const diaryTurn = new lambda.Function(this, "DiaryTurn", {
      runtime: lambda.Runtime.PYTHON_3_14,
      handler: "agents.harness_bridge.diary_turn_handler",
      code: repoCode,
      layers: [agentsLayer],
      timeout: TURN_LAMBDA_TIMEOUT,
      environment: {
        FRAMES_TABLE_NAME: props.framesTable.tableName,
        GAMES_TABLE_NAME: props.gamesTable.tableName,
      },
      logGroup: new logs.LogGroup(this, "DiaryTurnLogs", {
        retention: logs.RetentionDays.ONE_WEEK,
      }),
    });
    props.framesTable.grant(diaryTurn, "dynamodb:BatchWriteItem");
    props.gamesTable.grant(
      diaryTurn,
      "dynamodb:UpdateItem",
      "dynamodb:PutItem",
      "dynamodb:TransactWriteItems",
    );
    diaryTurn.addToRolePolicy(
      new iam.PolicyStatement({
        actions: ["bedrock-agentcore:InvokeAgentRuntime"],
        resources: powerRuntimeInvocationResources,
      }),
    );
    const writeInitialBoardState = new sfnTasks.LambdaInvoke(this, "WriteInitialBoardState", {
      lambdaFunction: frameWriter,
      payload: sfn.TaskInput.fromObject({
        "gameId.$": "$.gameId",
        frame: {
          type: "BOARD_STATE",
          "phase.$": "$.gameState.phase",
          "timestamp.$": "$$.State.EnteredTime",
          "payload.$": "$.gameState",
        },
      }),
      payloadResponseOnly: true,
      resultPath: sfn.JsonPath.DISCARD,
    });
    // The model identity (provider + modelId) is read from the game's own resolved config (not a
    // value baked in at CDK synth time) so that changing a power's model only requires
    // redeploying Agent/Data, never
    // Orchestration too — each power name is still known at synth, so the JSONPath per entry
    // below is a static literal, not a runtime-computed key lookup.
    const computeRuntimeModels = new sfn.Pass(this, "ComputeRuntimeModels", {
      parameters: {
        runtimes: Object.entries(props.runtimeArns).map(([power, runtimeArn]) => ({
          power,
          runtimeArn,
          "modelId.$": `$.config.powers.${power}.modelId`,
          "provider.$": `$.config.powers.${power}.provider`,
        })),
      },
      resultPath: "$.runtimeModels",
    });
    const prepareNegotiation = new sfn.Pass(this, "PrepareNegotiation", {
      inputPath: "$.runtimeModels.runtimes",
      resultPath: "$.runtimes",
    });
    const initializeTurnState = new sfn.Pass(this, "InitializeTurnState", {
      result: sfn.Result.fromObject({ turn: 1, yearEnd: false }),
      resultPath: "$.turnState",
    });
    const initializeNarrative = new sfn.Pass(this, "InitializeNarrative", {
      result: sfn.Result.fromString(""),
      resultPath: "$.narrativeSummary",
    });
    // The narrator fires once at each season boundary, right before negotiation begins, and
    // recaps the season that just ended (or gives the Spring 1901 welcome at game start). isWelcome
    // tells the narrator which mode it is in.
    const markWelcomeNarrator = new sfn.Pass(this, "MarkWelcomeNarrator", {
      result: sfn.Result.fromBoolean(true),
      resultPath: "$.isWelcome",
    });
    const markSeasonNarrator = new sfn.Pass(this, "MarkSeasonNarrator", {
      result: sfn.Result.fromBoolean(false),
      resultPath: "$.isWelcome",
    });
    // The narrator handler returns { narrativeSummary, narration }; these two Pass states copy the
    // fresh values into the execution state so negotiation can read them.
    const updateNarration = new sfn.Pass(this, "UpdateNarration", {
      inputPath: "$.narratorTurn.narration",
      resultPath: "$.narration",
    });
    // Infra-level narrator failure: keep the previous summary, clear the season narration so the
    // new season's negotiation still proceeds.
    const clearNarration = new sfn.Pass(this, "ClearNarration", {
      result: sfn.Result.fromString(""),
      resultPath: "$.narration",
    });
    const initializeNegotiationRound = new sfn.Pass(this, "InitializeNegotiationRound", {
      result: sfn.Result.fromObject({ round: 1 }),
      resultPath: "$.negotiation",
    });
    const negotiationTurns = new sfn.Map(this, "NegotiationTurns", {
      itemsPath: "$.runtimes",
      itemSelector: {
        "runtimeArn.$": "$$.Map.Item.Value.runtimeArn",
        "power.$": "$$.Map.Item.Value.power",
        "modelId.$": "$$.Map.Item.Value.modelId",
        "provider.$": "$$.Map.Item.Value.provider",
        "gameId.$": "$.gameId",
        "gameState.$": "$.gameState",
        "narration.$": "$.narration",
        "config.$": "$.config",
        "round.$": "$.negotiation.round",
      },
      maxConcurrency: 7,
      resultPath: "$.negotiationTurns",
    });
    // Consolidates what used to be three chained Tasks (load inbox, invoke Runtime, write
    // messages) into one Lambda invocation - collapses the Map's per-power span count from
    // ~7 states to 1, and the Lambda now resolves malformed tool calls itself via an in-session
    // toolResult correction loop instead of raising and hitting a Step Functions Catch. Only a
    // genuine infra-level failure (Lambda/task timeout, or an unexpected uncaught error) reaches
    // this Catch, since the Lambda handles AgentTimeoutError/AgentMalformedOutputError itself.
    const invokeNegotiationTurn = new sfnTasks.LambdaInvoke(this, "InvokeNegotiationTurn", {
      lambdaFunction: negotiationTurn,
      payload: sfn.TaskInput.fromObject({
        "runtimeArn.$": "$.runtimeArn",
        "gameId.$": "$.gameId",
        "power.$": "$.power",
        "modelId.$": "$.modelId",
        "provider.$": "$.provider",
        "gameState.$": "$.gameState",
        "round.$": "$.round",
        "narration.$": "$.narration",
        "config.$": "$.config",
      }),
      payloadResponseOnly: true,
      resultPath: "$.result",
      taskTimeout: TURN_TASK_TIMEOUT,
    });
    const writeNegotiationInfraFailure = new sfnTasks.LambdaInvoke(
      this,
      "WriteNegotiationInfraFailure",
      {
        lambdaFunction: frameWriter,
        payload: sfn.TaskInput.fromObject({
          "gameId.$": "$.gameId",
          frame: {
            type: "DEGRADED_EVENT",
            "phase.$": "$.gameState.phase",
            "timestamp.$": "$$.State.EnteredTime",
            payload: {
              "power.$": "$.power",
              reason: "TIMEOUT",
              fallback: "SKIP",
              stage: "NEGOTIATION",
              "detail.$": "$.error.Cause",
              "round.$": "$.round",
            },
          },
          infraFailure: infraFailureTelemetry(),
        }),
        payloadResponseOnly: true,
        resultPath: "$.infraFailureFrame",
      },
    );
    const markNegotiationInfraFailureNotReady = new sfn.Pass(
      this,
      "MarkNegotiationInfraFailureNotReady",
      {
        result: sfn.Result.fromObject({ written: 0, ready: false }),
        resultPath: "$.result",
      },
    );
    // Each item's state carries the whole game state, config and narration; the Map would otherwise
    // return seven copies of it, and only the readiness flag is read.
    const keepNegotiationReadiness = new sfn.Pass(this, "KeepNegotiationReadiness", {
      parameters: { "ready.$": "$.result.ready" },
    });
    writeNegotiationInfraFailure.next(markNegotiationInfraFailureNotReady);
    markNegotiationInfraFailureNotReady.next(keepNegotiationReadiness);
    invokeNegotiationTurn.addCatch(writeNegotiationInfraFailure, {
      errors: ["States.ALL"],
      resultPath: "$.error",
    });
    negotiationTurns.itemProcessor(invokeNegotiationTurn.next(keepNegotiationReadiness));
    const finishNegotiation = new sfn.Pass(this, "FinishNegotiation", {
      result: sfn.Result.fromObject({ complete: true }),
      resultPath: "$.negotiationComplete",
    });
    // $.runtimes shrinks as powers are eliminated, so the Map result can hold fewer than one entry
    // per configured power; a slot that is absent must count as ready rather than fail the Choice.
    const allPowersReady = sfn.Condition.and(
      ...Object.keys(props.runtimeArns).map((_, index) =>
        sfn.Condition.or(
          sfn.Condition.isNotPresent(`$.negotiationTurns[${index}]`),
          sfn.Condition.booleanEquals(`$.negotiationTurns[${index}].ready`, true),
        ),
      ),
    );
    const incrementNegotiationRound = new sfn.Pass(this, "IncrementNegotiationRound", {
      parameters: {
        "round.$": "States.MathAdd($.negotiation.round, 1)",
      },
      resultPath: "$.negotiation",
    });
    const evaluateNegotiation = new sfn.Choice(this, "EvaluateNegotiation")
      .when(allPowersReady, finishNegotiation)
      .when(
        sfn.Condition.numberGreaterThanEqualsJsonPath(
          "$.negotiation.round",
          "$.config.timing.maxNegotiationRounds",
        ),
        finishNegotiation,
      )
      .otherwise(incrementNegotiationRound);
    negotiationTurns.next(evaluateNegotiation);
    incrementNegotiationRound.next(negotiationTurns);
    // All three season boundaries (welcome / mid-year / year-end) funnel into the narrator and
    // then re-enter negotiation through here.
    initializeNegotiationRound.next(negotiationTurns);

    const ordersPhase = new sfn.Map(this, "OrdersPhase", {
      itemsPath: "$.runtimes",
      itemSelector: {
        "runtimeArn.$": "$$.Map.Item.Value.runtimeArn",
        "power.$": "$$.Map.Item.Value.power",
        "modelId.$": "$$.Map.Item.Value.modelId",
        "provider.$": "$$.Map.Item.Value.provider",
        "gameId.$": "$.gameId",
        "gameState.$": "$.gameState",
        "config.$": "$.config",
        "negotiationRound.$": "$.negotiation.round",
      },
      maxConcurrency: 7,
      resultPath: "$.orderResults",
    });
    // Consolidates what used to be a chained Map itemProcessor (invoke Runtime, extract orders,
    // validate via the engine Lambda, write frames - retried by starting a brand new,
    // disconnected Runtime invocation) into one Lambda invocation. The Lambda now resolves a
    // missing/illegal submit_orders call itself via an in-session toolResult correction loop, so
    // the model actually learns whether its call succeeded or failed instead of starting a new
    // turn with no memory of the rejection. Only a genuine infra-level failure (Lambda/task
    // timeout, or an unexpected uncaught error) reaches this Catch.
    const invokeOrdersTurn = new sfnTasks.LambdaInvoke(this, "InvokeOrdersTurn", {
      lambdaFunction: ordersTurn,
      payload: sfn.TaskInput.fromObject({
        "runtimeArn.$": "$.runtimeArn",
        "gameId.$": "$.gameId",
        "power.$": "$.power",
        "modelId.$": "$.modelId",
        "provider.$": "$.provider",
        "gameState.$": "$.gameState",
        "config.$": "$.config",
        "negotiationRound.$": "$.negotiationRound",
      }),
      payloadResponseOnly: true,
      taskTimeout: TURN_TASK_TIMEOUT,
    });
    const writeOrdersInfraFailure = new sfnTasks.LambdaInvoke(this, "WriteOrdersInfraFailure", {
      lambdaFunction: frameWriter,
      payload: sfn.TaskInput.fromObject({
        "gameId.$": "$.gameId",
        frame: {
          type: "DEGRADED_EVENT",
          "phase.$": "$.gameState.phase",
          "timestamp.$": "$$.State.EnteredTime",
          payload: {
            "power.$": "$.power",
            reason: "TIMEOUT",
            fallback: "HOLD",
            stage: "ORDERS",
            "detail.$": "$.error.Cause",
          },
        },
        infraFailure: infraFailureTelemetry(),
      }),
      payloadResponseOnly: true,
      resultPath: "$.infraFailureFrame",
    });
    const markOrdersInfraFailureFallback = new sfn.Pass(this, "MarkOrdersInfraFailureFallback", {
      parameters: { "power.$": "$.power", orders: [] },
    });
    writeOrdersInfraFailure.next(markOrdersInfraFailureFallback);
    invokeOrdersTurn.addCatch(writeOrdersInfraFailure, {
      errors: ["States.ALL"],
      resultPath: "$.error",
    });
    ordersPhase.itemProcessor(invokeOrdersTurn);
    const captureMovementResolutionPhase = new sfn.Pass(this, "CaptureMovementResolutionPhase", {
      parameters: { "phase.$": "$.gameState.phase" },
      resultPath: "$.resolutionPhase",
    });
    const adjudicateOrders = new sfnTasks.LambdaInvoke(this, "AdjudicateOrders", {
      lambdaFunction: props.engineFunction,
      payload: sfn.TaskInput.fromObject({
        action: "adjudicate_movement",
        "state.$": "$.gameState",
        "orders.$": "$.orderResults",
      }),
      payloadResponseOnly: true,
      resultPath: "$.gameState",
    });
    const writeResolutionFrames = new sfnTasks.LambdaInvoke(this, "WriteResolutionFrames", {
      lambdaFunction: frameWriter,
      payload: sfn.TaskInput.fromObject({
        "gameId.$": "$.gameId",
        frames: [
          {
            type: "RESOLUTION",
            "phase.$": "$.resolutionPhase.phase",
            "timestamp.$": "$$.State.EnteredTime",
            "payload.$": "$.gameState.orderOutcomes",
          },
          {
            type: "BOARD_STATE",
            "phase.$": "$.gameState.phase",
            "timestamp.$": "$$.State.EnteredTime",
            "payload.$": "$.gameState",
          },
        ],
      }),
      payloadResponseOnly: true,
      resultPath: sfn.JsonPath.DISCARD,
    });
    const invokeNarratorTurn = new sfnTasks.LambdaInvoke(this, "InvokeNarratorTurn", {
      lambdaFunction: narratorTurn,
      payload: sfn.TaskInput.fromObject({
        runtimeArn: props.narratorRuntimeArn,
        "gameId.$": "$.gameId",
        "gameState.$": "$.gameState",
        "isWelcome.$": "$.isWelcome",
        "previousSummary.$": "$.narrativeSummary",
        "config.$": "$.config",
      }),
      payloadResponseOnly: true,
      resultPath: "$.narratorTurn",
      taskTimeout: TURN_TASK_TIMEOUT,
    });
    const writeNarratorInfraFailure = new sfnTasks.LambdaInvoke(this, "WriteNarratorInfraFailure", {
      lambdaFunction: frameWriter,
      payload: sfn.TaskInput.fromObject({
        "gameId.$": "$.gameId",
        frame: {
          type: "DEGRADED_EVENT",
          "phase.$": "$.gameState.phase",
          "timestamp.$": "$$.State.EnteredTime",
          payload: {
            power: "NARRATOR",
            reason: "TIMEOUT",
            fallback: "SKIP",
            stage: "NARRATION",
            "detail.$": "$.error.Cause",
          },
        },
        infraFailure: infraFailureTelemetry(false),
      }),
      payloadResponseOnly: true,
      resultPath: sfn.JsonPath.DISCARD,
    });
    invokeNarratorTurn.addCatch(writeNarratorInfraFailure, {
      errors: ["States.ALL"],
      resultPath: "$.error",
    });
    const updateNarrativeSummary = new sfn.Pass(this, "UpdateNarrativeSummary", {
      inputPath: "$.narratorTurn.narrativeSummary",
      resultPath: "$.narrativeSummary",
    });
    // All three season boundaries funnel into invokeNarratorTurn; on success the fresh narration
    // and summary are persisted and negotiation begins, and on infra failure the narration is
    // cleared and negotiation still begins.
    invokeNarratorTurn
      .next(updateNarrativeSummary)
      .next(updateNarration)
      .next(initializeNegotiationRound);
    writeNarratorInfraFailure.next(clearNarration).next(initializeNegotiationRound);
    const diaryPhase = new sfn.Map(this, "DiaryPhase", {
      itemsPath: "$.runtimes",
      itemSelector: {
        "runtimeArn.$": "$$.Map.Item.Value.runtimeArn",
        "power.$": "$$.Map.Item.Value.power",
        "modelId.$": "$$.Map.Item.Value.modelId",
        "provider.$": "$$.Map.Item.Value.provider",
        "gameId.$": "$.gameId",
        "gameState.$": "$.gameState",
        "config.$": "$.config",
      },
      maxConcurrency: 7,
      resultPath: "$.diaryResults",
    });
    const invokeDiaryTurn = new sfnTasks.LambdaInvoke(this, "InvokeDiaryTurn", {
      lambdaFunction: diaryTurn,
      payload: sfn.TaskInput.fromObject({
        "runtimeArn.$": "$.runtimeArn",
        "gameId.$": "$.gameId",
        "power.$": "$.power",
        "modelId.$": "$.modelId",
        "provider.$": "$.provider",
        "gameState.$": "$.gameState",
        "config.$": "$.config",
      }),
      payloadResponseOnly: true,
      taskTimeout: TURN_TASK_TIMEOUT,
    });
    const writeDiaryInfraFailure = new sfnTasks.LambdaInvoke(this, "WriteDiaryInfraFailure", {
      lambdaFunction: frameWriter,
      payload: sfn.TaskInput.fromObject({
        "gameId.$": "$.gameId",
        frame: {
          type: "DEGRADED_EVENT",
          "phase.$": "$.gameState.phase",
          "timestamp.$": "$$.State.EnteredTime",
          payload: {
            "power.$": "$.power",
            reason: "TIMEOUT",
            fallback: "SKIP",
            stage: "DIARY",
            "detail.$": "$.error.Cause",
          },
        },
        infraFailure: infraFailureTelemetry(),
      }),
      payloadResponseOnly: true,
      resultPath: sfn.JsonPath.DISCARD,
    });
    invokeDiaryTurn.addCatch(writeDiaryInfraFailure, {
      errors: ["States.ALL"],
      resultPath: "$.error",
    });
    diaryPhase.itemProcessor(invokeDiaryTurn);

    // A second diary visit, identical in shape, recaps Winter Adjustments specifically - it
    // runs only when that phase happens, right after DiaryPhase has already recapped this
    // season's movement (and any retreats), so every phase that can produce order outcomes
    // gets its own diary entry before $.gameState.orderOutcomes moves on to the next one.
    const buildsDiaryPhase = new sfn.Map(this, "BuildsDiaryPhase", {
      itemsPath: "$.runtimes",
      itemSelector: {
        "runtimeArn.$": "$$.Map.Item.Value.runtimeArn",
        "power.$": "$$.Map.Item.Value.power",
        "modelId.$": "$$.Map.Item.Value.modelId",
        "provider.$": "$$.Map.Item.Value.provider",
        "gameId.$": "$.gameId",
        "gameState.$": "$.gameState",
        "config.$": "$.config",
      },
      maxConcurrency: 7,
      resultPath: "$.buildsDiaryResults",
    });
    const invokeBuildsDiaryTurn = new sfnTasks.LambdaInvoke(this, "InvokeBuildsDiaryTurn", {
      lambdaFunction: diaryTurn,
      payload: sfn.TaskInput.fromObject({
        "runtimeArn.$": "$.runtimeArn",
        "gameId.$": "$.gameId",
        "power.$": "$.power",
        "modelId.$": "$.modelId",
        "provider.$": "$.provider",
        "gameState.$": "$.gameState",
        "config.$": "$.config",
      }),
      payloadResponseOnly: true,
      taskTimeout: TURN_TASK_TIMEOUT,
    });
    const writeBuildsDiaryInfraFailure = new sfnTasks.LambdaInvoke(
      this,
      "WriteBuildsDiaryInfraFailure",
      {
        lambdaFunction: frameWriter,
        payload: sfn.TaskInput.fromObject({
          "gameId.$": "$.gameId",
          frame: {
            type: "DEGRADED_EVENT",
            "phase.$": "$.gameState.phase",
            "timestamp.$": "$$.State.EnteredTime",
            payload: {
              "power.$": "$.power",
              reason: "TIMEOUT",
              fallback: "SKIP",
              stage: "DIARY",
              "detail.$": "$.error.Cause",
            },
          },
          infraFailure: infraFailureTelemetry(),
        }),
        payloadResponseOnly: true,
        resultPath: sfn.JsonPath.DISCARD,
      },
    );
    invokeBuildsDiaryTurn.addCatch(writeBuildsDiaryInfraFailure, {
      errors: ["States.ALL"],
      resultPath: "$.error",
    });
    buildsDiaryPhase.itemProcessor(invokeBuildsDiaryTurn);

    // --- Season loop: retreats, then winter builds, then diary + win-condition check ---

    const selectRetreatRuntimes = new sfnTasks.LambdaInvoke(this, "SelectRetreatRuntimes", {
      lambdaFunction: props.engineFunction,
      payload: sfn.TaskInput.fromObject({
        action: "select_retreat_powers",
        "state.$": "$.gameState",
        "runtimes.$": "$.runtimes",
      }),
      payloadResponseOnly: true,
      resultPath: "$.retreatSelection",
    });
    const retreatTurns = new sfn.Map(this, "RetreatTurns", {
      itemsPath: "$.retreatSelection.items",
      itemSelector: {
        "runtimeArn.$": "$$.Map.Item.Value.runtimeArn",
        "power.$": "$$.Map.Item.Value.power",
        "modelId.$": "$$.Map.Item.Value.modelId",
        "provider.$": "$$.Map.Item.Value.provider",
        "gameId.$": "$.gameId",
        "gameState.$": "$.gameState",
        "config.$": "$.config",
      },
      maxConcurrency: 7,
      resultPath: "$.retreatResults",
    });
    const invokeRetreatTurn = new sfnTasks.LambdaInvoke(this, "InvokeRetreatTurn", {
      lambdaFunction: retreatsTurn,
      payload: sfn.TaskInput.fromObject({
        "runtimeArn.$": "$.runtimeArn",
        "gameId.$": "$.gameId",
        "power.$": "$.power",
        "modelId.$": "$.modelId",
        "provider.$": "$.provider",
        "gameState.$": "$.gameState",
        "config.$": "$.config",
      }),
      payloadResponseOnly: true,
      taskTimeout: TURN_TASK_TIMEOUT,
    });
    const writeRetreatsInfraFailure = new sfnTasks.LambdaInvoke(this, "WriteRetreatsInfraFailure", {
      lambdaFunction: frameWriter,
      payload: sfn.TaskInput.fromObject({
        "gameId.$": "$.gameId",
        frame: {
          type: "DEGRADED_EVENT",
          "phase.$": "$.gameState.phase",
          "timestamp.$": "$$.State.EnteredTime",
          payload: {
            "power.$": "$.power",
            reason: "TIMEOUT",
            fallback: "DISBAND",
            stage: "RETREATS",
            "detail.$": "$.error.Cause",
          },
        },
        infraFailure: infraFailureTelemetry(),
      }),
      payloadResponseOnly: true,
      resultPath: sfn.JsonPath.DISCARD,
    });
    const markRetreatsInfraFailureFallback = new sfn.Pass(
      this,
      "MarkRetreatsInfraFailureFallback",
      {
        parameters: { "power.$": "$.power", orders: [] },
      },
    );
    writeRetreatsInfraFailure.next(markRetreatsInfraFailureFallback);
    invokeRetreatTurn.addCatch(writeRetreatsInfraFailure, {
      errors: ["States.ALL"],
      resultPath: "$.error",
    });
    retreatTurns.itemProcessor(invokeRetreatTurn);
    const captureRetreatsResolutionPhase = new sfn.Pass(this, "CaptureRetreatsResolutionPhase", {
      parameters: { "phase.$": "$.gameState.phase" },
      resultPath: "$.resolutionPhase",
    });
    const adjudicateRetreats = new sfnTasks.LambdaInvoke(this, "AdjudicateRetreats", {
      lambdaFunction: props.engineFunction,
      payload: sfn.TaskInput.fromObject({
        action: "adjudicate_retreats",
        "state.$": "$.gameState",
        "orders.$": "$.retreatResults",
      }),
      payloadResponseOnly: true,
      resultPath: "$.gameState",
    });
    const writeRetreatsResolutionFrames = new sfnTasks.LambdaInvoke(
      this,
      "WriteRetreatsResolutionFrames",
      {
        lambdaFunction: frameWriter,
        payload: sfn.TaskInput.fromObject({
          "gameId.$": "$.gameId",
          frames: [
            {
              type: "RESOLUTION",
              "phase.$": "$.resolutionPhase.phase",
              "timestamp.$": "$$.State.EnteredTime",
              "payload.$": "$.gameState.orderOutcomes",
            },
            {
              type: "BOARD_STATE",
              "phase.$": "$.gameState.phase",
              "timestamp.$": "$$.State.EnteredTime",
              "payload.$": "$.gameState",
            },
          ],
        }),
        payloadResponseOnly: true,
        resultPath: sfn.JsonPath.DISCARD,
      },
    );
    selectRetreatRuntimes
      .next(retreatTurns)
      .next(captureRetreatsResolutionPhase)
      .next(adjudicateRetreats)
      .next(writeRetreatsResolutionFrames)
      .next(diaryPhase);
    // DiaryPhase now fires unconditionally after movement (and any retreats) resolve, before
    // Winter Adjustments would otherwise overwrite $.gameState.orderOutcomes out from under it.
    const selectAdjustmentRuntimes = new sfnTasks.LambdaInvoke(this, "SelectAdjustmentRuntimes", {
      lambdaFunction: props.engineFunction,
      payload: sfn.TaskInput.fromObject({
        action: "select_adjustment_powers",
        "state.$": "$.gameState",
        "runtimes.$": "$.runtimes",
      }),
      payloadResponseOnly: true,
      resultPath: "$.adjustmentSelection",
    });
    const buildTurns = new sfn.Map(this, "BuildTurns", {
      itemsPath: "$.adjustmentSelection.items",
      itemSelector: {
        "runtimeArn.$": "$$.Map.Item.Value.runtimeArn",
        "power.$": "$$.Map.Item.Value.power",
        "modelId.$": "$$.Map.Item.Value.modelId",
        "provider.$": "$$.Map.Item.Value.provider",
        "requiredCount.$": "$$.Map.Item.Value.requiredCount",
        "availableBuildLocations.$": "$$.Map.Item.Value.availableBuildLocations",
        "gameId.$": "$.gameId",
        "gameState.$": "$.gameState",
        "config.$": "$.config",
      },
      maxConcurrency: 7,
      resultPath: "$.buildResults",
    });
    const invokeBuildTurn = new sfnTasks.LambdaInvoke(this, "InvokeBuildTurn", {
      lambdaFunction: buildsTurn,
      payload: sfn.TaskInput.fromObject({
        "runtimeArn.$": "$.runtimeArn",
        "gameId.$": "$.gameId",
        "power.$": "$.power",
        "modelId.$": "$.modelId",
        "provider.$": "$.provider",
        "requiredCount.$": "$.requiredCount",
        "availableBuildLocations.$": "$.availableBuildLocations",
        "gameState.$": "$.gameState",
        "config.$": "$.config",
      }),
      payloadResponseOnly: true,
      taskTimeout: TURN_TASK_TIMEOUT,
    });
    const writeBuildsInfraFailure = new sfnTasks.LambdaInvoke(this, "WriteBuildsInfraFailure", {
      lambdaFunction: frameWriter,
      payload: sfn.TaskInput.fromObject({
        "gameId.$": "$.gameId",
        frame: {
          type: "DEGRADED_EVENT",
          "phase.$": "$.gameState.phase",
          "timestamp.$": "$$.State.EnteredTime",
          payload: {
            "power.$": "$.power",
            reason: "TIMEOUT",
            fallback: "SKIP",
            stage: "BUILDS",
            "detail.$": "$.error.Cause",
          },
        },
        infraFailure: infraFailureTelemetry(),
      }),
      payloadResponseOnly: true,
      resultPath: sfn.JsonPath.DISCARD,
    });
    const markBuildsInfraFailureFallback = new sfn.Pass(this, "MarkBuildsInfraFailureFallback", {
      parameters: { "power.$": "$.power", orders: [] },
    });
    writeBuildsInfraFailure.next(markBuildsInfraFailureFallback);
    invokeBuildTurn.addCatch(writeBuildsInfraFailure, {
      errors: ["States.ALL"],
      resultPath: "$.error",
    });
    buildTurns.itemProcessor(invokeBuildTurn);
    const captureAdjustmentsResolutionPhase = new sfn.Pass(
      this,
      "CaptureAdjustmentsResolutionPhase",
      {
        parameters: { "phase.$": "$.gameState.phase" },
        resultPath: "$.resolutionPhase",
      },
    );
    const adjudicateAdjustments = new sfnTasks.LambdaInvoke(this, "AdjudicateAdjustments", {
      lambdaFunction: props.engineFunction,
      payload: sfn.TaskInput.fromObject({
        action: "adjudicate_adjustments",
        "state.$": "$.gameState",
        "orders.$": "$.buildResults",
      }),
      payloadResponseOnly: true,
      resultPath: "$.gameState",
    });
    const writeAdjustmentsResolutionFrames = new sfnTasks.LambdaInvoke(
      this,
      "WriteAdjustmentsResolutionFrames",
      {
        lambdaFunction: frameWriter,
        payload: sfn.TaskInput.fromObject({
          "gameId.$": "$.gameId",
          frames: [
            {
              type: "RESOLUTION",
              "phase.$": "$.resolutionPhase.phase",
              "timestamp.$": "$$.State.EnteredTime",
              "payload.$": "$.gameState.orderOutcomes",
            },
            {
              type: "BOARD_STATE",
              "phase.$": "$.gameState.phase",
              "timestamp.$": "$$.State.EnteredTime",
              "payload.$": "$.gameState",
            },
          ],
        }),
        payloadResponseOnly: true,
        resultPath: sfn.JsonPath.DISCARD,
      },
    );
    const selectActivePowers = new sfnTasks.LambdaInvoke(this, "SelectActivePowers", {
      lambdaFunction: props.engineFunction,
      payload: sfn.TaskInput.fromObject({
        action: "select_active_powers",
        "state.$": "$.gameState",
        "runtimes.$": "$.runtimes",
      }),
      payloadResponseOnly: true,
      resultPath: "$.activePowers",
    });
    const writeEliminationFrame = new sfnTasks.LambdaInvoke(this, "WriteEliminationFrame", {
      lambdaFunction: frameWriter,
      payload: sfn.TaskInput.fromObject({
        "gameId.$": "$.gameId",
        frame: {
          type: "ELIMINATION",
          "phase.$": "$.resolutionPhase.phase",
          "timestamp.$": "$$.State.EnteredTime",
          payload: { "powers.$": "$.activePowers.eliminated" },
        },
      }),
      payloadResponseOnly: true,
      resultPath: sfn.JsonPath.DISCARD,
    });
    const updateActiveRuntimes = new sfn.Pass(this, "UpdateActiveRuntimes", {
      inputPath: "$.activePowers.items",
      resultPath: "$.runtimes",
    });
    const checkEliminations = new sfn.Choice(this, "CheckEliminations")
      .when(sfn.Condition.isPresent("$.activePowers.eliminated[0]"), writeEliminationFrame)
      .otherwise(updateActiveRuntimes);
    writeEliminationFrame.next(updateActiveRuntimes);
    selectActivePowers.next(checkEliminations);
    // Eliminations are written before the adjustments RESOLUTION/BOARD_STATE frames, and under the
    // Winter phase that caused them ($.gameState.phase has already advanced to the next Spring),
    // so the replay shows the elimination in Winter and the Winter group still ends on its own
    // RESOLUTION rather than on a frame that follows the next phase's board.
    selectAdjustmentRuntimes
      .next(buildTurns)
      .next(captureAdjustmentsResolutionPhase)
      .next(adjudicateAdjustments)
      .next(selectActivePowers);
    // A power's supply-center count can only reach 18 while it still has a Runtime entry
    // (eliminated powers were already dropped from $.runtimes by SelectActivePowers above).
    const soloVictory = sfn.Condition.or(
      ...Object.keys(props.runtimeArns).map((power) =>
        sfn.Condition.isPresent(`$.gameState.supplyCenters.${power}[17]`),
      ),
    );
    const lastPowerStanding = sfn.Condition.isPresent("$.activePowers.soloWinner");
    const turnLimitReached = sfn.Condition.numberGreaterThanEqualsJsonPath(
      "$.turnState.turn",
      "$.config.timing.maxGameTurns",
    );
    const markGameEndReason = (id: string, reason: string): sfn.Pass =>
      new sfn.Pass(this, id, {
        result: sfn.Result.fromString(reason),
        resultPath: "$.gameEndReason",
      });
    const markSoloVictory = markGameEndReason("MarkSoloVictory", "SOLO_VICTORY");
    const markLastPowerStanding = markGameEndReason("MarkLastPowerStanding", "LAST_POWER_STANDING");
    const markTurnLimit = markGameEndReason("MarkTurnLimit", "TURN_LIMIT");
    const computeStandings = new sfnTasks.LambdaInvoke(this, "ComputeStandings", {
      lambdaFunction: props.engineFunction,
      payload: sfn.TaskInput.fromObject({ action: "compute_standings", "state.$": "$.gameState" }),
      payloadResponseOnly: true,
      resultPath: "$.standings",
    });
    const writeGameEnd = new sfnTasks.LambdaInvoke(this, "WriteGameEnd", {
      lambdaFunction: frameWriter,
      payload: sfn.TaskInput.fromObject({
        "gameId.$": "$.gameId",
        frame: {
          type: "GAME_END",
          "phase.$": "$.gameState.phase",
          "timestamp.$": "$$.State.EnteredTime",
          payload: {
            "reason.$": "$.gameEndReason",
            "winners.$": "$.standings.winners",
            "standings.$": "$.standings.standings",
          },
        },
      }),
      payloadResponseOnly: true,
      resultPath: sfn.JsonPath.DISCARD,
    });
    markSoloVictory.next(computeStandings);
    markLastPowerStanding.next(computeStandings);
    markTurnLimit.next(computeStandings);
    computeStandings.next(writeGameEnd);
    const incrementTurn = new sfn.Pass(this, "IncrementTurn", {
      parameters: {
        "turn.$": "States.MathAdd($.turnState.turn, 1)",
        yearEnd: false,
      },
      resultPath: "$.turnState",
    });
    incrementTurn.next(markSeasonNarrator);
    const markYearEnd = new sfn.Pass(this, "MarkYearEnd", {
      result: sfn.Result.fromBoolean(true),
      resultPath: "$.turnState.yearEnd",
    });
    const checkWinCondition = new sfn.Choice(this, "CheckWinCondition")
      .when(soloVictory, markSoloVictory)
      .when(lastPowerStanding, markLastPowerStanding)
      .when(turnLimitReached, markTurnLimit)
      .otherwise(incrementTurn);
    const checkSpend = new sfnTasks.LambdaInvoke(this, "CheckSpend", {
      lambdaFunction: budgetStop,
      payload: sfn.TaskInput.fromObject({
        "gameId.$": "$.gameId",
        "phase.$": "$.gameState.phase",
        "timestamp.$": "$$.State.EnteredTime",
      }),
      payloadResponseOnly: true,
      resultPath: "$.spendCheck",
    });
    const budgetStopped = new sfn.Succeed(this, "BudgetStopped");
    const continueAfterSpendCheck = new sfn.Choice(this, "ContinueAfterSpendCheck")
      .when(sfn.Condition.booleanEquals("$.spendCheck.budgetStopped", true), budgetStopped)
      .when(sfn.Condition.booleanEquals("$.turnState.yearEnd", true), checkWinCondition)
      .otherwise(markSeasonNarrator);
    checkSpend.next(continueAfterSpendCheck);
    const checkNeedsAdjustments = new sfn.Choice(this, "CheckNeedsAdjustments")
      .when(
        sfn.Condition.stringMatches("$.gameState.phase", "*-WINTER-ADJUSTMENT"),
        selectAdjustmentRuntimes,
      )
      .otherwise(checkSpend);
    const checkNeedsRetreats = new sfn.Choice(this, "CheckNeedsRetreats")
      .when(sfn.Condition.stringMatches("$.gameState.phase", "*-RETREAT"), selectRetreatRuntimes)
      .otherwise(diaryPhase);
    // A season ends once its diary is written: abort here if a power was immobilized for the
    // configured number of consecutive seasons, otherwise carry on. Only Spring and Fall (after
    // DiaryPhase) are checked: the Winter window holds just the builds diary, so one flaky call
    // would abort a healthy game. Its frames roll into the next Spring window instead.
    const gameAborted = new sfn.Succeed(this, "GameAborted");
    const checkImmobilizedAfter = (id: string, next: sfn.IChainable): sfnTasks.LambdaInvoke => {
      const check = new sfnTasks.LambdaInvoke(this, `CheckImmobilized${id}`, {
        lambdaFunction: immobilizedCheck,
        payload: sfn.TaskInput.fromObject({
          "gameId.$": "$.gameId",
          "phase.$": "$.gameState.phase",
          "timestamp.$": "$$.State.EnteredTime",
        }),
        payloadResponseOnly: true,
        resultPath: "$.immobilityCheck",
      });
      // Fail open: a broken safety check must not kill a healthy game.
      check.addCatch(next, { errors: ["States.ALL"], resultPath: "$.immobilityCheckError" });
      check.next(
        new sfn.Choice(this, `ContinueAfterImmobilizedCheck${id}`)
          .when(sfn.Condition.booleanEquals("$.immobilityCheck.aborted", true), gameAborted)
          .otherwise(next),
      );
      return check;
    };
    diaryPhase.next(checkImmobilizedAfter("Season", checkNeedsAdjustments));
    // Only Winter Adjustments (year-end) reaches BuildsDiaryPhase, so only that path checks win
    // conditions and advances the turn counter. Both paths check spend after their turn completes,
    // then fire the season narrator (recapping the season that just ended) before negotiation.
    updateActiveRuntimes
      .next(writeAdjustmentsResolutionFrames)
      .next(buildsDiaryPhase)
      .next(markYearEnd)
      .next(checkSpend);
    markSeasonNarrator.next(invokeNarratorTurn);

    // The narrator no longer fires after movement. It now fires once per season, right before
    // negotiation (see the three .next(initializeNegotiationRound) fan-ins below: welcome at game
    // start, mid-year after the Spring/Fall diary, and year-end after the Winter diary), recapping
    // the season that just ended.
    finishNegotiation
      .next(ordersPhase)
      .next(captureMovementResolutionPhase)
      .next(adjudicateOrders)
      .next(writeResolutionFrames)
      .next(checkNeedsRetreats);

    const executionLogGroup = new logs.LogGroup(this, "GameStateMachineLogs", {
      // Explicit, name-pattern-matching name so the developer IAM policy can scope
      // logs access by ARN prefix instead of relying on tag-based conditions.
      logGroupName: `/aws/vendedlogs/states/AiDiplomacy-Orchestration-${props.namespace}-Game`,
      retention: logs.RetentionDays.ONE_WEEK,
      removalPolicy: undefined,
    });
    // Lambda returns a 409 CodeArtifactUserPendingException while it re-provisions a function
    // that went inactive (e.g. an idle container-image Lambda). It isn't covered by the default
    // LambdaInvoke service-exception retrier, so without this the first invoke fails the game.
    for (const task of this.node.findAll()) {
      if (task instanceof sfnTasks.LambdaInvoke) {
        task.addRetry({
          errors: ["Lambda.CodeArtifactUserPendingException"],
          interval: Duration.seconds(5),
          backoffRate: 2,
          maxAttempts: 6,
        });
      }
    }
    this.gameStateMachine = new sfn.StateMachine(this, "GameStateMachine", {
      stateMachineName: `AiDiplomacy-Orchestration-${props.namespace}-Game`,
      definitionBody: sfn.DefinitionBody.fromChainable(
        initializeBoard
          .next(writeInitialBoardState)
          .next(computeRuntimeModels)
          .next(prepareNegotiation)
          .next(initializeTurnState)
          .next(initializeNarrative)
          .next(markWelcomeNarrator)
          .next(invokeNarratorTurn),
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
