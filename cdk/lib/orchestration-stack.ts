import { Duration } from "aws-cdk-lib";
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
  readonly gamesTable: dynamodb.ITable;
  readonly harnessArns: Readonly<Record<string, string>>;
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
      timeout: Duration.seconds(30),
      code: lambda.Code.fromAsset(`${__dirname}/../..`, {
        exclude: [".git/**", ".venv/**", "cdk/**", "engine/**"],
      }),
      environment: {
        FRAMES_TABLE_NAME: props.framesTable.tableName,
        GAMES_TABLE_NAME: props.gamesTable.tableName,
      },
    });
    props.framesTable.grant(frameWriter, "dynamodb:BatchWriteItem");
    props.gamesTable.grant(frameWriter, "dynamodb:UpdateItem");
    const negotiationWriter = new lambda.Function(this, "NegotiationWriter", {
      runtime: lambda.Runtime.PYTHON_3_14,
      handler: "orchestration.negotiation_writer.lambda_handler",
      timeout: Duration.seconds(30),
      code: lambda.Code.fromAsset(`${__dirname}/../..`, {
        exclude: [".git/**", ".venv/**", "cdk/**", "engine/**"],
      }),
      environment: {
        FRAMES_TABLE_NAME: props.framesTable.tableName,
        GAMES_TABLE_NAME: props.gamesTable.tableName,
      },
    });
    props.framesTable.grant(negotiationWriter, "dynamodb:BatchWriteItem");
    props.gamesTable.grant(negotiationWriter, "dynamodb:UpdateItem");
    const negotiationContext = new lambda.Function(this, "NegotiationContext", {
      runtime: lambda.Runtime.PYTHON_3_14,
      handler: "orchestration.negotiation_context.lambda_handler",
      timeout: Duration.seconds(30),
      code: lambda.Code.fromAsset(`${__dirname}/../..`, {
        exclude: [".git/**", ".venv/**", "cdk/**", "engine/**"],
      }),
      environment: {
        FRAMES_TABLE_NAME: props.framesTable.tableName,
      },
    });
    props.framesTable.grant(negotiationContext, "dynamodb:Query");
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
    const prepareNegotiation = new sfn.Pass(this, "PrepareNegotiation", {
      result: sfn.Result.fromArray(
        Object.entries(props.harnessArns).map(([power, harnessArn]) => ({ power, harnessArn })),
      ),
      resultPath: "$.harnesses",
    });
    const initializeNegotiationRound = new sfn.Pass(this, "InitializeNegotiationRound", {
      result: sfn.Result.fromObject({ round: 1 }),
      resultPath: "$.negotiation",
    });
    const negotiationTurns = new sfn.Map(this, "NegotiationTurns", {
      itemsPath: "$.harnesses",
      itemSelector: {
        "harnessArn.$": "$$.Map.Item.Value.harnessArn",
        "power.$": "$$.Map.Item.Value.power",
        "gameId.$": "$.gameId",
        "gameState.$": "$.gameState",
        "config.$": "$.config",
        "round.$": "$.negotiation.round",
      },
      maxConcurrency: 7,
      resultPath: "$.negotiationTurns",
    });
    const loadNegotiationContext = new sfnTasks.LambdaInvoke(this, "LoadNegotiationContext", {
      lambdaFunction: negotiationContext,
      payload: sfn.TaskInput.fromObject({
        "gameId.$": "$.gameId",
        "power.$": "$.power",
      }),
      payloadResponseOnly: true,
      resultPath: "$.context",
    });
    const invokeHarness = new sfnTasks.LambdaInvoke(this, "InvokeHarness", {
      lambdaFunction: props.harnessBridge,
      payload: sfn.TaskInput.fromObject({
        "harnessArn.$": "$.harnessArn",
        "gameId.$": "$.gameId",
        "power.$": "$.power",
        "gameState.$": "$.gameState",
        "round.$": "$.round",
        "inbox.$": "$.context.messages",
      }),
      payloadResponseOnly: true,
      resultPath: "$.turn",
      taskTimeout: sfn.Timeout.at("$.config.timing.modelCallTimeoutSeconds"),
    });
    invokeHarness.addRetry({
      errors: ["BedrockThrottlingError", "States.Timeout"],
      interval: Duration.seconds(2),
      backoffRate: 2,
      maxAttempts: 4,
    });
    const writeNegotiationMessages = new sfnTasks.LambdaInvoke(this, "WriteNegotiationMessages", {
      lambdaFunction: negotiationWriter,
      payload: sfn.TaskInput.fromObject({
        "gameId.$": "$.gameId",
        "power.$": "$.power",
        "phase.$": "$.gameState.phase",
        "timestamp.$": "$$.State.EnteredTime",
        "maxMessages.$": "$.config.timing.maxMessagesPerAgentPerRound",
        "toolCalls.$": "$.turn.toolCalls",
      }),
      payloadResponseOnly: true,
      resultPath: "$.result",
    });
    const degradedFrameWriter = (id: string, reason: string): sfnTasks.LambdaInvoke =>
      new sfnTasks.LambdaInvoke(this, id, {
        lambdaFunction: frameWriter,
        payload: sfn.TaskInput.fromObject({
          "gameId.$": "$.gameId",
          frame: {
            type: "DEGRADED_EVENT",
            "phase.$": "$.gameState.phase",
            "timestamp.$": "$$.State.EnteredTime",
            payload: {
              "power.$": "$.power",
              reason,
              fallback: "SKIP",
              "detail.$": "$.error.Cause",
            },
          },
        }),
        payloadResponseOnly: true,
        resultPath: sfn.JsonPath.DISCARD,
      });
    const writeNegotiationTimeout = degradedFrameWriter("WriteNegotiationTimeout", "TIMEOUT");
    const writeNegotiationMalformed = degradedFrameWriter(
      "WriteNegotiationMalformed",
      "MALFORMED_OUTPUT",
    );
    invokeHarness.addCatch(writeNegotiationTimeout, {
      errors: ["States.Timeout", "Sandbox.Timedout", "AgentTimeoutError"],
      resultPath: "$.error",
    });
    invokeHarness.addCatch(writeNegotiationMalformed, {
      errors: ["AgentMalformedOutputError"],
      resultPath: "$.error",
    });
    writeNegotiationMessages.addCatch(writeNegotiationMalformed, {
      errors: ["States.TaskFailed"],
      resultPath: "$.error",
    });
    const markTimeoutNotReady = new sfn.Pass(this, "MarkTimeoutNotReady", {
      result: sfn.Result.fromObject({ written: 0, ready: false }),
      resultPath: "$.result",
    });
    const markMalformedNotReady = new sfn.Pass(this, "MarkMalformedNotReady", {
      result: sfn.Result.fromObject({ written: 0, ready: false }),
      resultPath: "$.result",
    });
    writeNegotiationTimeout.next(markTimeoutNotReady);
    writeNegotiationMalformed.next(markMalformedNotReady);
    negotiationTurns.itemProcessor(
      loadNegotiationContext.next(invokeHarness.next(writeNegotiationMessages)),
    );
    const finishNegotiation = new sfn.Pass(this, "FinishNegotiation", {
      result: sfn.Result.fromObject({ complete: true }),
      resultPath: "$.negotiationComplete",
    });
    const allPowersReady = sfn.Condition.and(
      ...Object.keys(props.harnessArns).map((_, index) =>
        sfn.Condition.booleanEquals(`$.negotiationTurns[${index}].result.ready`, true),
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

    const ordersPhase = new sfn.Map(this, "OrdersPhase", {
      itemsPath: "$.harnesses",
      itemSelector: {
        "harnessArn.$": "$$.Map.Item.Value.harnessArn",
        "power.$": "$$.Map.Item.Value.power",
        "gameId.$": "$.gameId",
        "gameState.$": "$.gameState",
        "config.$": "$.config",
        attemptState: { attempt: 0 },
      },
      maxConcurrency: 7,
      resultPath: "$.orderResults",
    });
    const buildInvokeOrdersHarness = (
      id: string,
      includeRetryReason: boolean,
    ): sfnTasks.LambdaInvoke => {
      const invoke = new sfnTasks.LambdaInvoke(this, id, {
        lambdaFunction: props.harnessBridge,
        payload: sfn.TaskInput.fromObject({
          "harnessArn.$": "$.harnessArn",
          "gameId.$": "$.gameId",
          "power.$": "$.power",
          "gameState.$": "$.gameState",
          phase: "orders",
          ...(includeRetryReason ? { "retryReason.$": "$.error.Cause" } : {}),
        }),
        payloadResponseOnly: true,
        resultPath: "$.turn",
        taskTimeout: sfn.Timeout.at("$.config.timing.modelCallTimeoutSeconds"),
      });
      return invoke;
    };
    const invokeOrdersHarness = buildInvokeOrdersHarness("InvokeOrdersHarness", false);
    const retryOrdersHarness = buildInvokeOrdersHarness("RetryOrdersHarness", true);
    const hasSubmitOrdersCall = sfn.Condition.isPresent("$.turn.submitOrders");
    const extractOrders = new sfn.Pass(this, "ExtractOrders", {
      inputPath: "$.turn.submitOrders.input.orders",
      resultPath: "$.orders",
    });
    const validateOrders = new sfnTasks.LambdaInvoke(this, "ValidateOrders", {
      lambdaFunction: props.engineFunction,
      payload: sfn.TaskInput.fromObject({
        action: "validate_orders",
        "state.$": "$.gameState",
        "power.$": "$.power",
        "orders.$": "$.orders",
      }),
      payloadResponseOnly: true,
      resultPath: "$.validated",
    });
    const writeOrderSubmitted = new sfnTasks.LambdaInvoke(this, "WriteOrderSubmitted", {
      lambdaFunction: frameWriter,
      payload: sfn.TaskInput.fromObject({
        "gameId.$": "$.gameId",
        frame: {
          type: "ORDER_SUBMITTED",
          "phase.$": "$.gameState.phase",
          "timestamp.$": "$$.State.EnteredTime",
          payload: {
            "power.$": "$.power",
            "orders.$": "$.orders",
          },
        },
      }),
      payloadResponseOnly: true,
      resultPath: sfn.JsonPath.DISCARD,
    });
    const markOrdersAccepted = new sfn.Pass(this, "MarkOrdersAccepted", {
      parameters: {
        "power.$": "$.power",
        "orders.$": "$.orders",
      },
    });
    const degradedOrdersFrameWriter = (id: string, reason: string): sfnTasks.LambdaInvoke =>
      new sfnTasks.LambdaInvoke(this, id, {
        lambdaFunction: frameWriter,
        payload: sfn.TaskInput.fromObject({
          "gameId.$": "$.gameId",
          frame: {
            type: "DEGRADED_EVENT",
            "phase.$": "$.gameState.phase",
            "timestamp.$": "$$.State.EnteredTime",
            payload: {
              "power.$": "$.power",
              reason,
              fallback: "HOLD",
              "detail.$": "$.error.Cause",
            },
          },
        }),
        payloadResponseOnly: true,
        resultPath: sfn.JsonPath.DISCARD,
      });
    const markOrdersFallbackHold = (id: string): sfn.Pass =>
      new sfn.Pass(this, id, { parameters: { "power.$": "$.power", orders: [] } });
    const writeOrdersTimeout = degradedOrdersFrameWriter("WriteOrdersTimeout", "TIMEOUT");
    const writeOrdersMalformed = degradedOrdersFrameWriter(
      "WriteOrdersMalformed",
      "MALFORMED_OUTPUT",
    );
    const writeOrdersIllegal = degradedOrdersFrameWriter("WriteOrdersIllegal", "ILLEGAL_ORDER");
    writeOrdersTimeout.next(markOrdersFallbackHold("MarkOrdersTimeoutFallback"));
    writeOrdersMalformed.next(markOrdersFallbackHold("MarkOrdersMalformedFallback"));
    writeOrdersIllegal.next(markOrdersFallbackHold("MarkOrdersIllegalFallback"));
    invokeOrdersHarness.addCatch(writeOrdersTimeout, {
      errors: ["States.Timeout", "Sandbox.Timedout", "AgentTimeoutError"],
      resultPath: "$.error",
    });
    invokeOrdersHarness.addCatch(writeOrdersMalformed, {
      errors: ["AgentMalformedOutputError"],
      resultPath: "$.error",
    });
    retryOrdersHarness.addCatch(writeOrdersTimeout, {
      errors: ["States.Timeout", "Sandbox.Timedout", "AgentTimeoutError"],
      resultPath: "$.error",
    });
    retryOrdersHarness.addCatch(writeOrdersMalformed, {
      errors: ["AgentMalformedOutputError"],
      resultPath: "$.error",
    });
    const markMissingSubmitOrders = new sfn.Pass(this, "MarkMissingSubmitOrders", {
      parameters: {
        Error: "MissingSubmitOrders",
        Cause:
          "You did not call submit_orders this turn. Call submit_orders with exactly one " +
          "order for every unit you control.",
      },
      resultPath: "$.error",
    });
    const checkSubmitOrdersCall = new sfn.Choice(this, "CheckSubmitOrdersCall")
      .when(hasSubmitOrdersCall, extractOrders)
      .otherwise(markMissingSubmitOrders);
    const incrementOrderAttempt = new sfn.Pass(this, "IncrementOrderAttempt", {
      parameters: { "attempt.$": "States.MathAdd($.attemptState.attempt, 1)" },
      resultPath: "$.attemptState",
    });
    const chooseOrdersFallback = new sfn.Choice(this, "ChooseOrdersFallback")
      .when(
        sfn.Condition.stringEquals("$.error.Error", "MissingSubmitOrders"),
        writeOrdersMalformed,
      )
      .otherwise(writeOrdersIllegal);
    const evaluateOrderRetry = new sfn.Choice(this, "EvaluateOrderRetry")
      .when(
        sfn.Condition.numberLessThanEqualsJsonPath(
          "$.attemptState.attempt",
          "$.config.timing.orderRetryLimit",
        ),
        retryOrdersHarness,
      )
      .otherwise(chooseOrdersFallback);
    validateOrders.addCatch(incrementOrderAttempt, {
      errors: ["IllegalOrderError"],
      resultPath: "$.error",
    });
    incrementOrderAttempt.next(evaluateOrderRetry);
    markMissingSubmitOrders.next(incrementOrderAttempt);
    extractOrders.next(validateOrders);
    validateOrders.next(writeOrderSubmitted).next(markOrdersAccepted);
    retryOrdersHarness.next(checkSubmitOrdersCall);
    ordersPhase.itemProcessor(invokeOrdersHarness.next(checkSubmitOrdersCall));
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
            "phase.$": "$.gameState.phase",
            "timestamp.$": "$$.State.EnteredTime",
            "payload.$": "$.orderResults",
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
    const diaryPhase = new sfn.Map(this, "DiaryPhase", {
      itemsPath: "$.harnesses",
      itemSelector: {
        "harnessArn.$": "$$.Map.Item.Value.harnessArn",
        "power.$": "$$.Map.Item.Value.power",
        "gameId.$": "$.gameId",
        "gameState.$": "$.gameState",
        "config.$": "$.config",
      },
      maxConcurrency: 7,
      resultPath: "$.diaryResults",
    });
    const invokeDiaryHarness = new sfnTasks.LambdaInvoke(this, "InvokeDiaryHarness", {
      lambdaFunction: props.harnessBridge,
      payload: sfn.TaskInput.fromObject({
        "harnessArn.$": "$.harnessArn",
        "gameId.$": "$.gameId",
        "power.$": "$.power",
        "gameState.$": "$.gameState",
        phase: "diary",
      }),
      payloadResponseOnly: true,
      resultPath: "$.turn",
      taskTimeout: sfn.Timeout.at("$.config.timing.modelCallTimeoutSeconds"),
    });
    const hasDiaryEntryCall = sfn.Condition.isPresent("$.turn.diaryEntry");
    const writeDiaryEntry = new sfnTasks.LambdaInvoke(this, "WriteDiaryEntry", {
      lambdaFunction: frameWriter,
      payload: sfn.TaskInput.fromObject({
        "gameId.$": "$.gameId",
        frame: {
          type: "DIARY_ENTRY",
          "phase.$": "$.gameState.phase",
          "timestamp.$": "$$.State.EnteredTime",
          payload: {
            "power.$": "$.power",
            "summary.$": "$.turn.diaryEntry.input.summary",
            "plan.$": "$.turn.diaryEntry.input.plan",
          },
        },
      }),
      payloadResponseOnly: true,
      resultPath: sfn.JsonPath.DISCARD,
    });
    const degradedDiaryFrameWriter = (id: string, reason: string): sfnTasks.LambdaInvoke =>
      new sfnTasks.LambdaInvoke(this, id, {
        lambdaFunction: frameWriter,
        payload: sfn.TaskInput.fromObject({
          "gameId.$": "$.gameId",
          frame: {
            type: "DEGRADED_EVENT",
            "phase.$": "$.gameState.phase",
            "timestamp.$": "$$.State.EnteredTime",
            payload: {
              "power.$": "$.power",
              reason,
              fallback: "SKIP",
              "detail.$": "$.error.Cause",
            },
          },
        }),
        payloadResponseOnly: true,
        resultPath: sfn.JsonPath.DISCARD,
      });
    const writeDiaryTimeout = degradedDiaryFrameWriter("WriteDiaryTimeout", "TIMEOUT");
    const writeDiaryMalformed = degradedDiaryFrameWriter("WriteDiaryMalformed", "MALFORMED_OUTPUT");
    invokeDiaryHarness.addCatch(writeDiaryTimeout, {
      errors: ["States.Timeout", "Sandbox.Timedout", "AgentTimeoutError"],
      resultPath: "$.error",
    });
    invokeDiaryHarness.addCatch(writeDiaryMalformed, {
      errors: ["AgentMalformedOutputError"],
      resultPath: "$.error",
    });
    const skipDiaryEntry = new sfn.Pass(this, "SkipDiaryEntry");
    const checkDiaryEntryCall = new sfn.Choice(this, "CheckDiaryEntryCall")
      .when(hasDiaryEntryCall, writeDiaryEntry)
      .otherwise(skipDiaryEntry);
    diaryPhase.itemProcessor(invokeDiaryHarness.next(checkDiaryEntryCall));
    finishNegotiation
      .next(ordersPhase)
      .next(adjudicateOrders)
      .next(writeResolutionFrames)
      .next(diaryPhase);


    const executionLogGroup = new logs.LogGroup(this, "GameStateMachineLogs", {
      retention: logs.RetentionDays.ONE_WEEK,
      removalPolicy: undefined,
    });
    this.gameStateMachine = new sfn.StateMachine(this, "GameStateMachine", {
      definitionBody: sfn.DefinitionBody.fromChainable(
        initializeBoard
          .next(writeInitialBoardState)
          .next(prepareNegotiation)
          .next(initializeNegotiationRound)
          .next(negotiationTurns),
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
