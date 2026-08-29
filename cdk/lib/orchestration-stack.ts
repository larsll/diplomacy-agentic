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
  readonly narratorHarnessArn: string;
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
        exclude: [".git/**", ".venv/**", "cdk/**", "engine/**", "web/**"],
      }),
      environment: {
        FRAMES_TABLE_NAME: props.framesTable.tableName,
        GAMES_TABLE_NAME: props.gamesTable.tableName,
      },
      // Explicit LogGroup (not the Lambda service's implicit one) so it inherits the stack's
      // "Application" tag and the developer IAM policy's tag-conditioned logs:* grant applies.
      logGroup: new logs.LogGroup(this, "FrameWriterLogs", { retention: logs.RetentionDays.ONE_WEEK }),
    });
    props.framesTable.grant(frameWriter, "dynamodb:BatchWriteItem");
    props.gamesTable.grant(frameWriter, "dynamodb:UpdateItem");
    const negotiationWriter = new lambda.Function(this, "NegotiationWriter", {
      runtime: lambda.Runtime.PYTHON_3_14,
      handler: "orchestration.negotiation_writer.lambda_handler",
      timeout: Duration.seconds(30),
      code: lambda.Code.fromAsset(`${__dirname}/../..`, {
        exclude: [".git/**", ".venv/**", "cdk/**", "engine/**", "web/**"],
      }),
      environment: {
        FRAMES_TABLE_NAME: props.framesTable.tableName,
        GAMES_TABLE_NAME: props.gamesTable.tableName,
      },
      logGroup: new logs.LogGroup(this, "NegotiationWriterLogs", {
        retention: logs.RetentionDays.ONE_WEEK,
      }),
    });
    props.framesTable.grant(negotiationWriter, "dynamodb:BatchWriteItem");
    props.gamesTable.grant(negotiationWriter, "dynamodb:UpdateItem");
    const negotiationContext = new lambda.Function(this, "NegotiationContext", {
      runtime: lambda.Runtime.PYTHON_3_14,
      handler: "orchestration.negotiation_context.lambda_handler",
      timeout: Duration.seconds(30),
      code: lambda.Code.fromAsset(`${__dirname}/../..`, {
        exclude: [".git/**", ".venv/**", "cdk/**", "engine/**", "web/**"],
      }),
      environment: {
        FRAMES_TABLE_NAME: props.framesTable.tableName,
      },
      logGroup: new logs.LogGroup(this, "NegotiationContextLogs", {
        retention: logs.RetentionDays.ONE_WEEK,
      }),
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
    // modelId is read from the game's own resolved config (not a value baked in at CDK synth
    // time) so that changing a power's model only requires redeploying Agent/Data, never
    // Orchestration too — each power name is still known at synth, so the JSONPath per entry
    // below is a static literal, not a runtime-computed key lookup.
    const computeHarnessModels = new sfn.Pass(this, "ComputeHarnessModels", {
      parameters: {
        harnesses: Object.entries(props.harnessArns).map(([power, harnessArn]) => ({
          power,
          harnessArn,
          "modelId.$": `$.config.powers.${power}.modelId`,
        })),
      },
      resultPath: "$.harnessModels",
    });
    const prepareNegotiation = new sfn.Pass(this, "PrepareNegotiation", {
      inputPath: "$.harnessModels.harnesses",
      resultPath: "$.harnesses",
    });
    const initializeTurnState = new sfn.Pass(this, "InitializeTurnState", {
      result: sfn.Result.fromObject({ turn: 1 }),
      resultPath: "$.turnState",
    });
    const initializeNarrative = new sfn.Pass(this, "InitializeNarrative", {
      result: sfn.Result.fromString(""),
      resultPath: "$.narrativeSummary",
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
        "modelId.$": "$$.Map.Item.Value.modelId",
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
        "modelId.$": "$.modelId",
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
              stage: "NEGOTIATION",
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
        "modelId.$": "$$.Map.Item.Value.modelId",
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
          "modelId.$": "$.modelId",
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
              stage: "ORDERS",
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
    const invokeNarratorHarness = new sfnTasks.LambdaInvoke(this, "InvokeNarratorHarness", {
      lambdaFunction: props.harnessBridge,
      payload: sfn.TaskInput.fromObject({
        harnessArn: props.narratorHarnessArn,
        power: "NARRATOR",
        "gameId.$": "$.gameId",
        "gameState.$": "$.gameState",
        "resolution.$": "$.orderResults",
        "previousSummary.$": "$.narrativeSummary",
        phase: "narrate",
      }),
      payloadResponseOnly: true,
      resultPath: "$.narratorTurn",
      taskTimeout: sfn.Timeout.at("$.config.timing.modelCallTimeoutSeconds"),
    });
    const hasNarrateCall = sfn.Condition.isPresent("$.narratorTurn.narration");
    const writeNarrationFrame = new sfnTasks.LambdaInvoke(this, "WriteNarrationFrame", {
      lambdaFunction: frameWriter,
      payload: sfn.TaskInput.fromObject({
        "gameId.$": "$.gameId",
        frame: {
          type: "NARRATION",
          "phase.$": "$.gameState.phase",
          "timestamp.$": "$$.State.EnteredTime",
          payload: { "bulletin.$": "$.narratorTurn.narration.input.bulletin" },
        },
      }),
      payloadResponseOnly: true,
      resultPath: sfn.JsonPath.DISCARD,
    });
    const updateNarrativeSummary = new sfn.Pass(this, "UpdateNarrativeSummary", {
      inputPath: "$.narratorTurn.narration.input.summary",
      resultPath: "$.narrativeSummary",
    });
    const skipNarration = new sfn.Pass(this, "SkipNarration");
    const checkNarrateCall = new sfn.Choice(this, "CheckNarrateCall")
      .when(hasNarrateCall, writeNarrationFrame)
      .otherwise(skipNarration);
    writeNarrationFrame.next(updateNarrativeSummary);
    const degradedNarratorFrameWriter = (id: string, reason: string): sfnTasks.LambdaInvoke =>
      new sfnTasks.LambdaInvoke(this, id, {
        lambdaFunction: frameWriter,
        payload: sfn.TaskInput.fromObject({
          "gameId.$": "$.gameId",
          frame: {
            type: "DEGRADED_EVENT",
            "phase.$": "$.gameState.phase",
            "timestamp.$": "$$.State.EnteredTime",
            payload: {
              power: "NARRATOR",
              reason,
              fallback: "SKIP",
              stage: "NARRATION",
              "detail.$": "$.error.Cause",
            },
          },
        }),
        payloadResponseOnly: true,
        resultPath: sfn.JsonPath.DISCARD,
      });
    const writeNarratorTimeout = degradedNarratorFrameWriter("WriteNarratorTimeout", "TIMEOUT");
    const writeNarratorMalformed = degradedNarratorFrameWriter(
      "WriteNarratorMalformed",
      "MALFORMED_OUTPUT",
    );
    invokeNarratorHarness.addCatch(writeNarratorTimeout, {
      errors: ["States.Timeout", "Sandbox.Timedout", "AgentTimeoutError"],
      resultPath: "$.error",
    });
    invokeNarratorHarness.addCatch(writeNarratorMalformed, {
      errors: ["AgentMalformedOutputError"],
      resultPath: "$.error",
    });
    invokeNarratorHarness.next(checkNarrateCall);
    const diaryPhase = new sfn.Map(this, "DiaryPhase", {
      itemsPath: "$.harnesses",
      itemSelector: {
        "harnessArn.$": "$$.Map.Item.Value.harnessArn",
        "power.$": "$$.Map.Item.Value.power",
        "modelId.$": "$$.Map.Item.Value.modelId",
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
        "modelId.$": "$.modelId",
        "gameState.$": "$.gameState",
        phase: "diary",
      }),
      payloadResponseOnly: true,
      resultPath: "$.turn",
      taskTimeout: sfn.Timeout.at("$.config.timing.modelCallTimeoutSeconds"),
    });
    const hasDiaryEntryCall = sfn.Condition.isPresent("$.turn.diaryEntry");
    const seedDiaryDefaults = new sfn.Pass(this, "SeedDiaryDefaults", {
      result: sfn.Result.fromObject({ summary: "", plan: "" }),
      resultPath: "$.diaryDefaults",
    });
    const mergeDiaryEntryInput = new sfn.Pass(this, "MergeDiaryEntryInput", {
      parameters: {
        "merged.$": "States.JsonMerge($.diaryDefaults, $.turn.diaryEntry.input, false)",
      },
      resultPath: "$.diaryEntryNormalized",
    });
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
            "summary.$": "$.diaryEntryNormalized.merged.summary",
            "plan.$": "$.diaryEntryNormalized.merged.plan",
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
              stage: "DIARY",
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
      .when(hasDiaryEntryCall, seedDiaryDefaults)
      .otherwise(skipDiaryEntry);
    seedDiaryDefaults.next(mergeDiaryEntryInput).next(writeDiaryEntry);
    diaryPhase.itemProcessor(invokeDiaryHarness.next(checkDiaryEntryCall));

    // --- Season loop: retreats, then winter builds, then diary + win-condition check ---
    const checkNeedsAdjustments = new sfn.Choice(this, "CheckNeedsAdjustments");

    const selectRetreatHarnesses = new sfnTasks.LambdaInvoke(this, "SelectRetreatHarnesses", {
      lambdaFunction: props.engineFunction,
      payload: sfn.TaskInput.fromObject({
        action: "select_retreat_powers",
        "state.$": "$.gameState",
        "harnesses.$": "$.harnesses",
      }),
      payloadResponseOnly: true,
      resultPath: "$.retreatSelection",
    });
    const retreatsPhase = new sfn.Map(this, "RetreatsPhase", {
      itemsPath: "$.retreatSelection.items",
      itemSelector: {
        "harnessArn.$": "$$.Map.Item.Value.harnessArn",
        "power.$": "$$.Map.Item.Value.power",
        "modelId.$": "$$.Map.Item.Value.modelId",
        "gameId.$": "$.gameId",
        "gameState.$": "$.gameState",
        "config.$": "$.config",
        attemptState: { attempt: 0 },
      },
      maxConcurrency: 7,
      resultPath: "$.retreatResults",
    });
    const buildInvokeRetreatsHarness = (
      id: string,
      includeRetryReason: boolean,
    ): sfnTasks.LambdaInvoke =>
      new sfnTasks.LambdaInvoke(this, id, {
        lambdaFunction: props.harnessBridge,
        payload: sfn.TaskInput.fromObject({
          "harnessArn.$": "$.harnessArn",
          "gameId.$": "$.gameId",
          "power.$": "$.power",
          "modelId.$": "$.modelId",
          "gameState.$": "$.gameState",
          phase: "retreats",
          ...(includeRetryReason ? { "retryReason.$": "$.error.Cause" } : {}),
        }),
        payloadResponseOnly: true,
        resultPath: "$.turn",
        taskTimeout: sfn.Timeout.at("$.config.timing.modelCallTimeoutSeconds"),
      });
    const invokeRetreatsHarness = buildInvokeRetreatsHarness("InvokeRetreatsHarness", false);
    const retryRetreatsHarness = buildInvokeRetreatsHarness("RetryRetreatsHarness", true);
    const extractRetreatOrders = new sfn.Pass(this, "ExtractRetreatOrders", {
      inputPath: "$.turn.submitOrders.input.orders",
      resultPath: "$.orders",
    });
    const validateRetreatOrders = new sfnTasks.LambdaInvoke(this, "ValidateRetreatOrders", {
      lambdaFunction: props.engineFunction,
      payload: sfn.TaskInput.fromObject({
        action: "validate_retreat_orders",
        "state.$": "$.gameState",
        "power.$": "$.power",
        "orders.$": "$.orders",
      }),
      payloadResponseOnly: true,
      resultPath: "$.validated",
    });
    const writeRetreatOrderSubmitted = new sfnTasks.LambdaInvoke(
      this,
      "WriteRetreatOrderSubmitted",
      {
        lambdaFunction: frameWriter,
        payload: sfn.TaskInput.fromObject({
          "gameId.$": "$.gameId",
          frame: {
            type: "ORDER_SUBMITTED",
            "phase.$": "$.gameState.phase",
            "timestamp.$": "$$.State.EnteredTime",
            payload: { "power.$": "$.power", "orders.$": "$.orders" },
          },
        }),
        payloadResponseOnly: true,
        resultPath: sfn.JsonPath.DISCARD,
      },
    );
    const markRetreatOrdersAccepted = new sfn.Pass(this, "MarkRetreatOrdersAccepted", {
      parameters: { "power.$": "$.power", "orders.$": "$.orders" },
    });
    const degradedRetreatsFrameWriter = (id: string, reason: string): sfnTasks.LambdaInvoke =>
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
              fallback: "DISBAND",
              stage: "RETREATS",
              "detail.$": "$.error.Cause",
            },
          },
        }),
        payloadResponseOnly: true,
        resultPath: sfn.JsonPath.DISCARD,
      });
    const markRetreatsFallback = (id: string): sfn.Pass =>
      new sfn.Pass(this, id, { parameters: { "power.$": "$.power", orders: [] } });
    const writeRetreatsTimeout = degradedRetreatsFrameWriter("WriteRetreatsTimeout", "TIMEOUT");
    const writeRetreatsMalformed = degradedRetreatsFrameWriter(
      "WriteRetreatsMalformed",
      "MALFORMED_OUTPUT",
    );
    const writeRetreatsIllegal = degradedRetreatsFrameWriter(
      "WriteRetreatsIllegal",
      "ILLEGAL_ORDER",
    );
    writeRetreatsTimeout.next(markRetreatsFallback("MarkRetreatsTimeoutFallback"));
    writeRetreatsMalformed.next(markRetreatsFallback("MarkRetreatsMalformedFallback"));
    writeRetreatsIllegal.next(markRetreatsFallback("MarkRetreatsIllegalFallback"));
    invokeRetreatsHarness.addCatch(writeRetreatsTimeout, {
      errors: ["States.Timeout", "Sandbox.Timedout", "AgentTimeoutError"],
      resultPath: "$.error",
    });
    invokeRetreatsHarness.addCatch(writeRetreatsMalformed, {
      errors: ["AgentMalformedOutputError"],
      resultPath: "$.error",
    });
    retryRetreatsHarness.addCatch(writeRetreatsTimeout, {
      errors: ["States.Timeout", "Sandbox.Timedout", "AgentTimeoutError"],
      resultPath: "$.error",
    });
    retryRetreatsHarness.addCatch(writeRetreatsMalformed, {
      errors: ["AgentMalformedOutputError"],
      resultPath: "$.error",
    });
    const markMissingSubmitOrdersRetreats = new sfn.Pass(this, "MarkMissingSubmitOrdersRetreats", {
      parameters: {
        Error: "MissingSubmitOrders",
        Cause:
          "You did not call submit_orders this turn. Call submit_orders with exactly one " +
          "RETREAT or DISBAND order for every dislodged unit you control.",
      },
      resultPath: "$.error",
    });
    const checkSubmitOrdersCallRetreats = new sfn.Choice(this, "CheckSubmitOrdersCallRetreats")
      .when(hasSubmitOrdersCall, extractRetreatOrders)
      .otherwise(markMissingSubmitOrdersRetreats);
    const incrementRetreatAttempt = new sfn.Pass(this, "IncrementRetreatAttempt", {
      parameters: { "attempt.$": "States.MathAdd($.attemptState.attempt, 1)" },
      resultPath: "$.attemptState",
    });
    const chooseRetreatsFallback = new sfn.Choice(this, "ChooseRetreatsFallback")
      .when(
        sfn.Condition.stringEquals("$.error.Error", "MissingSubmitOrders"),
        writeRetreatsMalformed,
      )
      .otherwise(writeRetreatsIllegal);
    const evaluateRetreatRetry = new sfn.Choice(this, "EvaluateRetreatRetry")
      .when(
        sfn.Condition.numberLessThanEqualsJsonPath(
          "$.attemptState.attempt",
          "$.config.timing.orderRetryLimit",
        ),
        retryRetreatsHarness,
      )
      .otherwise(chooseRetreatsFallback);
    validateRetreatOrders.addCatch(incrementRetreatAttempt, {
      errors: ["IllegalOrderError"],
      resultPath: "$.error",
    });
    incrementRetreatAttempt.next(evaluateRetreatRetry);
    markMissingSubmitOrdersRetreats.next(incrementRetreatAttempt);
    extractRetreatOrders.next(validateRetreatOrders);
    validateRetreatOrders.next(writeRetreatOrderSubmitted).next(markRetreatOrdersAccepted);
    retryRetreatsHarness.next(checkSubmitOrdersCallRetreats);
    retreatsPhase.itemProcessor(invokeRetreatsHarness.next(checkSubmitOrdersCallRetreats));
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
              "phase.$": "$.gameState.phase",
              "timestamp.$": "$$.State.EnteredTime",
              "payload.$": "$.retreatResults",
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
    selectRetreatHarnesses
      .next(retreatsPhase)
      .next(adjudicateRetreats)
      .next(writeRetreatsResolutionFrames)
      .next(checkNeedsAdjustments);
    const checkNeedsRetreats = new sfn.Choice(this, "CheckNeedsRetreats")
      .when(sfn.Condition.stringMatches("$.gameState.phase", "*-RETREAT"), selectRetreatHarnesses)
      .otherwise(checkNeedsAdjustments);

    const selectAdjustmentHarnesses = new sfnTasks.LambdaInvoke(this, "SelectAdjustmentHarnesses", {
      lambdaFunction: props.engineFunction,
      payload: sfn.TaskInput.fromObject({
        action: "select_adjustment_powers",
        "state.$": "$.gameState",
        "harnesses.$": "$.harnesses",
      }),
      payloadResponseOnly: true,
      resultPath: "$.adjustmentSelection",
    });
    const buildsPhase = new sfn.Map(this, "BuildsPhase", {
      itemsPath: "$.adjustmentSelection.items",
      itemSelector: {
        "harnessArn.$": "$$.Map.Item.Value.harnessArn",
        "power.$": "$$.Map.Item.Value.power",
        "modelId.$": "$$.Map.Item.Value.modelId",
        "requiredCount.$": "$$.Map.Item.Value.requiredCount",
        "availableBuildLocations.$": "$$.Map.Item.Value.availableBuildLocations",
        "gameId.$": "$.gameId",
        "gameState.$": "$.gameState",
        "config.$": "$.config",
        attemptState: { attempt: 0 },
        buildConfirmed: false,
      },
      maxConcurrency: 7,
      resultPath: "$.buildResults",
    });
    const buildInvokeBuildsHarness = (
      id: string,
      includeRetryReason: boolean,
    ): sfnTasks.LambdaInvoke =>
      new sfnTasks.LambdaInvoke(this, id, {
        lambdaFunction: props.harnessBridge,
        payload: sfn.TaskInput.fromObject({
          "harnessArn.$": "$.harnessArn",
          "gameId.$": "$.gameId",
          "power.$": "$.power",
          "modelId.$": "$.modelId",
          "gameState.$": "$.gameState",
          "requiredCount.$": "$.requiredCount",
          "availableBuildLocations.$": "$.availableBuildLocations",
          phase: "builds",
          ...(includeRetryReason
            ? { "retryReason.$": "$.error.Cause", "retryErrorType.$": "$.error.Error" }
            : {}),
        }),
        payloadResponseOnly: true,
        resultPath: "$.turn",
        taskTimeout: sfn.Timeout.at("$.config.timing.modelCallTimeoutSeconds"),
      });
    const invokeBuildsHarness = buildInvokeBuildsHarness("InvokeBuildsHarness", false);
    const retryBuildsHarness = buildInvokeBuildsHarness("RetryBuildsHarness", true);
    const extractBuildOrders = new sfn.Pass(this, "ExtractBuildOrders", {
      inputPath: "$.turn.submitOrders.input.orders",
      resultPath: "$.orders",
    });
    const validateAdjustmentOrders = new sfnTasks.LambdaInvoke(this, "ValidateAdjustmentOrders", {
      lambdaFunction: props.engineFunction,
      payload: sfn.TaskInput.fromObject({
        action: "validate_adjustment_orders",
        "state.$": "$.gameState",
        "power.$": "$.power",
        "orders.$": "$.orders",
      }),
      payloadResponseOnly: true,
      resultPath: "$.validated",
    });
    const writeBuildOrderSubmitted = new sfnTasks.LambdaInvoke(this, "WriteBuildOrderSubmitted", {
      lambdaFunction: frameWriter,
      payload: sfn.TaskInput.fromObject({
        "gameId.$": "$.gameId",
        frame: {
          type: "ORDER_SUBMITTED",
          "phase.$": "$.gameState.phase",
          "timestamp.$": "$$.State.EnteredTime",
          payload: { "power.$": "$.power", "orders.$": "$.orders" },
        },
      }),
      payloadResponseOnly: true,
      resultPath: sfn.JsonPath.DISCARD,
    });
    const markBuildOrdersAccepted = new sfn.Pass(this, "MarkBuildOrdersAccepted", {
      parameters: { "power.$": "$.power", "orders.$": "$.orders" },
    });
    const degradedBuildsFrameWriter = (id: string, reason: string): sfnTasks.LambdaInvoke =>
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
              stage: "BUILDS",
              "detail.$": "$.error.Cause",
            },
          },
        }),
        payloadResponseOnly: true,
        resultPath: sfn.JsonPath.DISCARD,
      });
    const markBuildsFallback = (id: string): sfn.Pass =>
      new sfn.Pass(this, id, { parameters: { "power.$": "$.power", orders: [] } });
    const writeBuildsTimeout = degradedBuildsFrameWriter("WriteBuildsTimeout", "TIMEOUT");
    const writeBuildsMalformed = degradedBuildsFrameWriter(
      "WriteBuildsMalformed",
      "MALFORMED_OUTPUT",
    );
    const writeBuildsIllegal = degradedBuildsFrameWriter("WriteBuildsIllegal", "ILLEGAL_ORDER");
    writeBuildsTimeout.next(markBuildsFallback("MarkBuildsTimeoutFallback"));
    writeBuildsMalformed.next(markBuildsFallback("MarkBuildsMalformedFallback"));
    writeBuildsIllegal.next(markBuildsFallback("MarkBuildsIllegalFallback"));
    invokeBuildsHarness.addCatch(writeBuildsTimeout, {
      errors: ["States.Timeout", "Sandbox.Timedout", "AgentTimeoutError"],
      resultPath: "$.error",
    });
    invokeBuildsHarness.addCatch(writeBuildsMalformed, {
      errors: ["AgentMalformedOutputError"],
      resultPath: "$.error",
    });
    retryBuildsHarness.addCatch(writeBuildsTimeout, {
      errors: ["States.Timeout", "Sandbox.Timedout", "AgentTimeoutError"],
      resultPath: "$.error",
    });
    retryBuildsHarness.addCatch(writeBuildsMalformed, {
      errors: ["AgentMalformedOutputError"],
      resultPath: "$.error",
    });
    const markMissingSubmitOrdersBuilds = new sfn.Pass(this, "MarkMissingSubmitOrdersBuilds", {
      parameters: {
        Error: "MissingSubmitOrders",
        Cause:
          "You did not call submit_orders this turn. Call submit_orders with your BUILD or " +
          "DISBAND orders for this phase, or an empty order list to forfeit them.",
      },
      resultPath: "$.error",
    });
    const checkSubmitOrdersCallBuilds = new sfn.Choice(this, "CheckSubmitOrdersCallBuilds")
      .when(hasSubmitOrdersCall, extractBuildOrders)
      .otherwise(markMissingSubmitOrdersBuilds);
    const incrementBuildAttempt = new sfn.Pass(this, "IncrementBuildAttempt", {
      parameters: { "attempt.$": "States.MathAdd($.attemptState.attempt, 1)" },
      resultPath: "$.attemptState",
    });
    const chooseBuildsFallback = new sfn.Choice(this, "ChooseBuildsFallback")
      .when(
        sfn.Condition.stringEquals("$.error.Error", "MissingSubmitOrders"),
        writeBuildsMalformed,
      )
      .otherwise(writeBuildsIllegal);
    const evaluateBuildRetry = new sfn.Choice(this, "EvaluateBuildRetry")
      .when(
        sfn.Condition.numberLessThanEqualsJsonPath(
          "$.attemptState.attempt",
          "$.config.timing.orderRetryLimit",
        ),
        retryBuildsHarness,
      )
      .otherwise(chooseBuildsFallback);
    validateAdjustmentOrders.addCatch(incrementBuildAttempt, {
      errors: ["IllegalOrderError"],
      resultPath: "$.error",
    });
    incrementBuildAttempt.next(evaluateBuildRetry);
    markMissingSubmitOrdersBuilds.next(incrementBuildAttempt);
    extractBuildOrders.next(validateAdjustmentOrders);

    const markBuildForfeitureConfirm = new sfn.Pass(this, "MarkBuildForfeitureConfirm", {
      parameters: {
        Error: "ConfirmBuildForfeiture",
        "Cause.$":
          "States.Format('You have {} build(s) available but submitted no BUILD orders. Are " +
          "you sure you want to forfeit them? Call submit_orders again with BUILD orders to use " +
          "them, or submit an empty order list again to confirm forfeiting.', $.requiredCount)",
      },
      resultPath: "$.error",
    });
    const markBuildConfirmedTrue = new sfn.Pass(this, "MarkBuildConfirmedTrue", {
      result: sfn.Result.fromBoolean(true),
      resultPath: "$.buildConfirmed",
    });
    markBuildForfeitureConfirm.next(markBuildConfirmedTrue).next(retryBuildsHarness);
    const checkBuildForfeiture = new sfn.Choice(this, "CheckBuildForfeiture")
      .when(
        sfn.Condition.and(
          sfn.Condition.numberGreaterThan("$.requiredCount", 0),
          sfn.Condition.not(sfn.Condition.isPresent("$.orders[0]")),
          sfn.Condition.not(sfn.Condition.booleanEquals("$.buildConfirmed", true)),
        ),
        markBuildForfeitureConfirm,
      )
      .otherwise(writeBuildOrderSubmitted);
    validateAdjustmentOrders.next(checkBuildForfeiture);
    writeBuildOrderSubmitted.next(markBuildOrdersAccepted);
    retryBuildsHarness.next(checkSubmitOrdersCallBuilds);
    buildsPhase.itemProcessor(invokeBuildsHarness.next(checkSubmitOrdersCallBuilds));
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
              "phase.$": "$.gameState.phase",
              "timestamp.$": "$$.State.EnteredTime",
              "payload.$": "$.buildResults",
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
        "harnesses.$": "$.harnesses",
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
          "phase.$": "$.gameState.phase",
          "timestamp.$": "$$.State.EnteredTime",
          payload: { "powers.$": "$.activePowers.eliminated" },
        },
      }),
      payloadResponseOnly: true,
      resultPath: sfn.JsonPath.DISCARD,
    });
    const updateActiveHarnesses = new sfn.Pass(this, "UpdateActiveHarnesses", {
      inputPath: "$.activePowers.items",
      resultPath: "$.harnesses",
    });
    const checkEliminations = new sfn.Choice(this, "CheckEliminations")
      .when(sfn.Condition.isPresent("$.activePowers.eliminated[0]"), writeEliminationFrame)
      .otherwise(updateActiveHarnesses);
    writeEliminationFrame.next(updateActiveHarnesses);
    // DiaryPhase runs after every movement/retreat phase, but the win-condition check (and the
    // once-per-year turn counter) must only run after Winter Adjustments, so each side marks
    // whether this is the year-end visit before funnelling into the shared DiaryPhase map.
    const markYearEnd = new sfn.Pass(this, "MarkYearEnd", {
      result: sfn.Result.fromBoolean(true),
      resultPath: "$.isYearEnd",
    });
    updateActiveHarnesses.next(markYearEnd).next(diaryPhase);
    selectActivePowers.next(checkEliminations);
    selectAdjustmentHarnesses
      .next(buildsPhase)
      .next(adjudicateAdjustments)
      .next(writeAdjustmentsResolutionFrames)
      .next(selectActivePowers);
    const markMidYear = new sfn.Pass(this, "MarkMidYear", {
      result: sfn.Result.fromBoolean(false),
      resultPath: "$.isYearEnd",
    });
    markMidYear.next(diaryPhase);
    checkNeedsAdjustments
      .when(
        sfn.Condition.stringMatches("$.gameState.phase", "*-WINTER-ADJUSTMENT"),
        selectAdjustmentHarnesses,
      )
      .otherwise(markMidYear);

    // A power's supply-center count can only reach 18 while it still has a harness entry
    // (eliminated powers were already dropped from $.harnesses by SelectActivePowers above).
    const soloVictory = sfn.Condition.or(
      ...Object.keys(props.harnessArns).map((power) =>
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
      parameters: { "turn.$": "States.MathAdd($.turnState.turn, 1)" },
      resultPath: "$.turnState",
    });
    incrementTurn.next(initializeNegotiationRound);
    const checkWinCondition = new sfn.Choice(this, "CheckWinCondition")
      .when(soloVictory, markSoloVictory)
      .when(lastPowerStanding, markLastPowerStanding)
      .when(turnLimitReached, markTurnLimit)
      .otherwise(incrementTurn);
    // Only the year-end (post-Winter-Adjustments) DiaryPhase visit checks win conditions and
    // advances the turn counter; mid-year visits (after Spring/Fall movement or retreats) go
    // straight back into the next negotiation round.
    const afterDiaryPhase = new sfn.Choice(this, "AfterDiaryPhase")
      .when(sfn.Condition.booleanEquals("$.isYearEnd", true), checkWinCondition)
      .otherwise(initializeNegotiationRound);
    diaryPhase.next(afterDiaryPhase);

    updateNarrativeSummary.next(checkNeedsRetreats);
    skipNarration.next(checkNeedsRetreats);
    writeNarratorTimeout.next(checkNeedsRetreats);
    writeNarratorMalformed.next(checkNeedsRetreats);

    finishNegotiation
      .next(ordersPhase)
      .next(adjudicateOrders)
      .next(writeResolutionFrames)
      .next(invokeNarratorHarness);

    const executionLogGroup = new logs.LogGroup(this, "GameStateMachineLogs", {
      // Explicit, name-pattern-matching name so the developer IAM policy can scope
      // logs access by ARN prefix instead of relying on tag-based conditions.
      logGroupName: `/aws/vendedlogs/states/AiDiplomacy-Orchestration-${props.stageName}-Game`,
      retention: logs.RetentionDays.ONE_WEEK,
      removalPolicy: undefined,
    });
    this.gameStateMachine = new sfn.StateMachine(this, "GameStateMachine", {
      stateMachineName: `AiDiplomacy-Orchestration-${props.stageName}-Game`,
      definitionBody: sfn.DefinitionBody.fromChainable(
        initializeBoard
          .next(writeInitialBoardState)
          .next(computeHarnessModels)
          .next(prepareNegotiation)
          .next(initializeTurnState)
          .next(initializeNarrative)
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
