import { join } from "node:path";

import { App } from "aws-cdk-lib";
import { Match, Template } from "aws-cdk-lib/assertions";

import { AiDiplomacyStage } from "../lib/application-stage";

const STACK_NAMES = ["Data", "Engine", "Agent", "Orchestration", "Api", "Web"];
// Keeps these tests independent of config/default-game-config.json, which is deployment data,
// not test fixture data, and changes independently of what these tests need to assert.
const TEST_GAME_CONFIG_PATH = join(__dirname, "fixtures/test-game-config.json");

describe.each(["dev", "demo"] as const)("%s application stage", (namespace) => {
  test("contains all six stage-aware stacks", () => {
    const app = new App();
    const stage = new AiDiplomacyStage(app, namespace, {
      env: { account: "111111111111", region: "eu-central-1" },
      namespace,
      bundlePythonDependencies: false,
      gameConfigPath: TEST_GAME_CONFIG_PATH,
    });

    expect(stage.applicationStacks).toHaveLength(6);
    expect(stage.applicationStacks.map((stack) => stack.stackName)).toEqual(
      STACK_NAMES.map((name) => `AiDiplomacy-${name}-${namespace}`),
    );
    expect(stage.applicationStacks.every((stack) => stack.namespace === namespace)).toBe(true);
  });
});

describe.each(["dev", "demo"] as const)("%s data stack", (namespace) => {
  test("stores games and replay frames in on-demand composite-key tables", () => {
    const app = new App();
    const stage = new AiDiplomacyStage(app, namespace, {
      env: { account: "111111111111", region: "eu-central-1" },
      namespace,
      bundlePythonDependencies: false,
      gameConfigPath: TEST_GAME_CONFIG_PATH,
    });
    const template = Template.fromStack(stage.applicationStacks[0]);

    template.resourceCountIs("AWS::DynamoDB::Table", 2);
    template.resourceCountIs("AWS::SSM::Parameter", 1);
    template.hasResourceProperties("AWS::DynamoDB::Table", {
      BillingMode: "PAY_PER_REQUEST",
      KeySchema: [
        { AttributeName: "PK", KeyType: "HASH" },
        { AttributeName: "SK", KeyType: "RANGE" },
      ],
      AttributeDefinitions: [
        { AttributeName: "PK", AttributeType: "S" },
        { AttributeName: "SK", AttributeType: "S" },
      ],
    });
  });
});

describe.each(["dev", "demo"] as const)("%s game creation infrastructure", (namespace) => {
  test("starts games through a stub state machine", () => {
    const app = new App();
    const stage = new AiDiplomacyStage(app, namespace, {
      env: { account: "111111111111", region: "eu-central-1" },
      namespace,
      bundlePythonDependencies: false,
      gameConfigPath: TEST_GAME_CONFIG_PATH,
    });

    const orchestrationTemplate = Template.fromStack(stage.applicationStacks[3]);
    const apiTemplate = Template.fromStack(stage.applicationStacks[4]);

    orchestrationTemplate.resourceCountIs("AWS::StepFunctions::StateMachine", 1);
    apiTemplate.resourceCountIs("AWS::Lambda::Function", 6);
    apiTemplate.hasResourceProperties("AWS::Lambda::Function", {
      Handler: "api.create_game.lambda_handler",
      Runtime: "python3.14",
    });
    apiTemplate.resourceCountIs("AWS::Cognito::UserPool", 1);
    apiTemplate.resourceCountIs("AWS::ApiGateway::RestApi", 1);
  });
});

describe.each(["dev", "demo"] as const)("%s web hosting infrastructure", (namespace) => {
  test("serves the SPA from an S3-origin CloudFront distribution", () => {
    const app = new App();
    const stage = new AiDiplomacyStage(app, namespace, {
      env: { account: "111111111111", region: "eu-central-1" },
      namespace,
      bundlePythonDependencies: false,
      gameConfigPath: TEST_GAME_CONFIG_PATH,
    });
    const template = Template.fromStack(stage.applicationStacks[5]);

    template.resourceCountIs("AWS::S3::Bucket", 1);
    template.resourceCountIs("AWS::CloudFront::Distribution", 1);
  });

  test("optionally configures CloudFront + Route53 custom domain wiring", () => {
    const app = new App();
    const stage = new AiDiplomacyStage(app, namespace, {
      env: { account: "111111111111", region: "eu-central-1" },
      namespace,
      bundlePythonDependencies: false,
      gameConfigPath: TEST_GAME_CONFIG_PATH,
      webCustomDomain: {
        domainName: `spa-${namespace}.example.com`,
        hostedZoneId: "Z0123456789ABCDEF",
        hostedZoneName: "example.com",
      },
    });
    const webTemplate = Template.fromStack(stage.applicationStacks[5]);
    const apiTemplate = Template.fromStack(stage.applicationStacks[4]);

    webTemplate.hasResourceProperties("AWS::CloudFront::Distribution", {
      DistributionConfig: {
        Aliases: [`spa-${namespace}.example.com`],
        ViewerCertificate: Match.objectLike({
          AcmCertificateArn: Match.anyValue(),
        }),
      },
    });
    webTemplate.resourceCountIs("AWS::Route53::RecordSet", 2);
    webTemplate.hasOutput("SiteUrl", { Value: `https://spa-${namespace}.example.com` });

    apiTemplate.hasResourceProperties("AWS::Lambda::Function", {
      Environment: {
        Variables: Match.objectLike({
          ALLOWED_ORIGINS: `https://spa-${namespace}.example.com,http://localhost:5173`,
        }),
      },
    });
    apiTemplate.hasResourceProperties("AWS::Cognito::UserPoolClient", {
      CallbackURLs: Match.arrayWith([
        Match.stringLikeRegexp("^https://spa-.*\\.example\\.com$"),
        "http://localhost:5173",
      ]),
      LogoutURLs: Match.arrayWith([
        Match.stringLikeRegexp("^https://spa-.*\\.example\\.com$"),
        "http://localhost:5173",
      ]),
    });
  });
});

describe.each(["dev", "demo"] as const)("%s agent infrastructure", (namespace) => {
  test("scopes adapter model access to the curated catalog", () => {
    const app = new App();
    const stage = new AiDiplomacyStage(app, namespace, {
      env: { account: "111111111111", region: "eu-central-1" },
      namespace,
      bundlePythonDependencies: false,
      gameConfigPath: TEST_GAME_CONFIG_PATH,
    });
    const template = Template.fromStack(stage.applicationStacks[2]);

    template.resourceCountIs("AWS::IAM::Policy", 8);
    template.resourceCountIs("AWS::Lambda::Function", 0);
    template.hasResourceProperties("AWS::IAM::Policy", {
      PolicyDocument: {
        Statement: Match.arrayWith([
          {
            Action: ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
            Effect: "Allow",
            Resource: Match.arrayWith([
              Match.objectLike({
                "Fn::Join": [
                  "",
                  Match.arrayWith([Match.stringLikeRegexp("inference-profile/eu\\..*")]),
                ],
              }),
              Match.objectLike({
                "Fn::Join": [
                  "",
                  Match.arrayWith([
                    Match.stringLikeRegexp("bedrock:\\*::foundation-model/anthropic\\..*"),
                  ]),
                ],
              }),
            ]),
          },
        ]),
      },
    });
    template.hasResourceProperties("AWS::IAM::Policy", {
      PolicyDocument: {
        Statement: Match.arrayWith([
          {
            Action: [
              "bedrock-agentcore:ListEvents",
              "bedrock-agentcore:GetEvent",
              "bedrock-agentcore:CreateEvent",
            ],
            Effect: "Allow",
            Resource: Match.anyValue(),
          },
          {
            Action: [
              "logs:PutResourcePolicy",
              "logs:CreateLogGroup",
              "logs:CreateLogStream",
              "logs:DescribeLogGroups",
              "logs:DescribeLogStreams",
              "logs:PutLogEvents",
            ],
            Effect: "Allow",
            Resource: "*",
          },
          {
            Action: [
              "xray:PutTraceSegments",
              "xray:PutTelemetryRecords",
              "xray:GetSamplingRules",
              "xray:GetSamplingTargets",
            ],
            Effect: "Allow",
            Resource: "*",
          },
          {
            Action: "cloudwatch:PutMetricData",
            Condition: {
              StringEquals: {
                "cloudwatch:namespace": "bedrock-agentcore",
              },
            },
            Effect: "Allow",
            Resource: "*",
          },
        ]),
      },
    });
  });

  test("provisions managed Harness execution with private AgentCore Memory", () => {
    const app = new App();
    const stage = new AiDiplomacyStage(app, namespace, {
      env: { account: "111111111111", region: "eu-central-1" },
      namespace,
      bundlePythonDependencies: false,
      gameConfigPath: TEST_GAME_CONFIG_PATH,
    });
    const template = Template.fromStack(stage.applicationStacks[2]);

    template.resourceCountIs("AWS::BedrockAgentCore::Memory", 1);
    template.hasResourceProperties("AWS::BedrockAgentCore::Memory", {
      EventExpiryDuration: 30,
    });
    template.resourceCountIs("AWS::BedrockAgentCore::Harness", 8);
    template.hasResourceProperties("AWS::BedrockAgentCore::Harness", {
      Memory: {
        AgentCoreMemoryConfiguration: {
          MessagesCount: 20,
        },
      },
      Truncation: {
        Strategy: "summarization",
        Config: {
          Summarization: {
            PreserveRecentMessages: 10,
          },
        },
      },
      Model: {
        BedrockModelConfig: {
          ModelId: "eu.anthropic.claude-sonnet-5",
        },
      },
      Tools: Match.arrayWith([
        {
          Type: "inline_function",
          Name: "submit_orders",
          Config: {
            InlineFunction: Match.objectLike({
              Description: "Submit the power's orders for the current phase.",
            }),
          },
        },
        {
          Type: "inline_function",
          Name: "send_messages",
          Config: {
            InlineFunction: Match.objectLike({
              Description:
                "Send one or more private or public negotiation messages in a single call. The 'messages' array must contain at least one message.",
            }),
          },
        },
      ]),
      SystemPrompt: [
        {
          Text: Match.stringLikeRegexp("Map adjacency:\\nAdriatic Sea:"),
        },
      ],
    });
    template.resourcePropertiesCountIs(
      "AWS::BedrockAgentCore::Harness",
      {
        Model: {
          BedrockModelConfig: {
            ModelId: "eu.anthropic.claude-sonnet-5",
          },
        },
      },
      6,
    );
    template.hasResourceProperties("AWS::BedrockAgentCore::Harness", {
      HarnessName: Match.stringLikeRegexp("ITALY$"),
      Model: {
        BedrockModelConfig: {
          ModelId: "nvidia.nemotron-super-3-120b",
          ApiFormat: "responses",
        },
      },
    });
  });

  test("provisions a single fixed-model narrator Harness distinct from the power Harnesses", () => {
    const app = new App();
    const stage = new AiDiplomacyStage(app, namespace, {
      env: { account: "111111111111", region: "eu-central-1" },
      namespace,
      bundlePythonDependencies: false,
      gameConfigPath: TEST_GAME_CONFIG_PATH,
    });
    const template = Template.fromStack(stage.applicationStacks[2]);

    template.hasResourceProperties("AWS::BedrockAgentCore::Harness", {
      HarnessName: Match.stringLikeRegexp("NARRATOR$"),
      Model: {
        BedrockModelConfig: {
          ModelId: "eu.amazon.nova-pro-v1:0",
        },
      },
      Tools: [
        {
          Type: "inline_function",
          Name: "narrate",
          Config: {
            InlineFunction: Match.objectLike({
              Description: Match.stringLikeRegexp("news-bulletin"),
            }),
          },
        },
      ],
    });
  });
});

describe.each(["dev", "demo"] as const)("%s game initialization workflow", (namespace) => {
  test("initializes the board and invokes all seven national Harnesses", () => {
    const app = new App();
    const stage = new AiDiplomacyStage(app, namespace, {
      env: { account: "111111111111", region: "eu-central-1" },
      namespace,
      bundlePythonDependencies: false,
      gameConfigPath: TEST_GAME_CONFIG_PATH,
    });
    const engineTemplate = Template.fromStack(stage.applicationStacks[1]);
    const orchestrationTemplate = Template.fromStack(stage.applicationStacks[3]);

    engineTemplate.resourceCountIs("AWS::Lambda::Function", 1);
    engineTemplate.hasResourceProperties("AWS::Lambda::Function", {
      PackageType: "Image",
    });
    orchestrationTemplate.hasResourceProperties("AWS::Lambda::Function", {
      Handler: "orchestration.frame_writer.lambda_handler",
      Runtime: "python3.14",
      Timeout: 30,
    });
    orchestrationTemplate.hasResourceProperties("AWS::Lambda::Function", {
      Handler: "agents.harness_bridge.negotiation_turn_handler",
      Runtime: "python3.14",
      Timeout: 240,
    });
    orchestrationTemplate.hasResourceProperties("AWS::Lambda::Function", {
      Handler: "agents.harness_bridge.orders_turn_handler",
      Runtime: "python3.14",
      Timeout: 240,
      Environment: {
        Variables: Match.objectLike({
          ENGINE_FUNCTION_NAME: Match.anyValue(),
        }),
      },
    });
    orchestrationTemplate.hasResourceProperties("AWS::Lambda::Function", {
      Handler: "agents.harness_bridge.retreats_turn_handler",
      Runtime: "python3.14",
      Timeout: 240,
      Environment: {
        Variables: Match.objectLike({
          ENGINE_FUNCTION_NAME: Match.anyValue(),
        }),
      },
    });
    orchestrationTemplate.hasResourceProperties("AWS::Lambda::Function", {
      Handler: "agents.harness_bridge.builds_turn_handler",
      Runtime: "python3.14",
      Timeout: 240,
      Environment: {
        Variables: Match.objectLike({
          ENGINE_FUNCTION_NAME: Match.anyValue(),
        }),
      },
    });
    orchestrationTemplate.hasResourceProperties("AWS::Lambda::Function", {
      Handler: "agents.harness_bridge.narrator_turn_handler",
      Runtime: "python3.14",
      Timeout: 240,
    });
    orchestrationTemplate.hasResourceProperties("AWS::Lambda::Function", {
      Handler: "agents.harness_bridge.diary_turn_handler",
      Runtime: "python3.14",
      Timeout: 240,
    });
    orchestrationTemplate.hasResourceProperties("AWS::IAM::Policy", {
      PolicyDocument: {
        Statement: Match.arrayWith([
          {
            Action: "lambda:InvokeFunction",
            Effect: "Allow",
            Resource: Match.anyValue(),
          },
        ]),
      },
    });
    orchestrationTemplate.hasResourceProperties("AWS::IAM::Policy", {
      PolicyDocument: {
        Statement: Match.arrayWith([
          {
            Action: ["dynamodb:Query", "dynamodb:BatchWriteItem"],
            Effect: "Allow",
            Resource: Match.anyValue(),
          },
          {
            Action: "dynamodb:UpdateItem",
            Effect: "Allow",
            Resource: Match.anyValue(),
          },
        ]),
      },
    });
    orchestrationTemplate.hasResourceProperties("AWS::IAM::Policy", {
      PolicyDocument: {
        Statement: Match.arrayWith([
          {
            Action: "dynamodb:BatchWriteItem",
            Effect: "Allow",
            Resource: Match.anyValue(),
          },
          {
            Action: "dynamodb:UpdateItem",
            Effect: "Allow",
            Resource: Match.anyValue(),
          },
        ]),
      },
    });
    orchestrationTemplate.hasResourceProperties("AWS::StepFunctions::StateMachine", {
      LoggingConfiguration: {
        Level: "ALL",
        IncludeExecutionData: true,
      },
      TracingConfiguration: {
        Enabled: true,
      },
      DefinitionString: Match.objectLike({
        "Fn::Join": [
          "",
          Match.arrayWith([
            Match.stringLikeRegexp(".*InitializeBoard.*\\$\\.gameState.*"),
            Match.stringLikeRegexp('.*"action":"initialize".*WriteInitialBoardState.*'),
            Match.stringLikeRegexp(".*BOARD_STATE.*ComputeHarnessModels.*AUSTRIA.*"),
            ...["ENGLAND", "FRANCE", "GERMANY", "ITALY", "RUSSIA", "TURKEY"].map((power) =>
              Match.stringLikeRegexp(`.*"power":"${power}".*`),
            ),
            Match.stringLikeRegexp(
              ".*InitializeTurnState.*InitializeNegotiationRound.*NegotiationTurns.*IncrementTurn.*States\\.MathAdd\\(\\$\\.turnState\\.turn, 1\\).*InitializeNegotiationRound.*NegotiationTurns.*InvokeNegotiationTurn.*BedrockThrottlingError.*MaxAttempts.*States.ALL.*WriteNegotiationInfraFailure.*",
            ),
            Match.stringLikeRegexp(
              ".*harnessArn.*gameId.*power.*modelId.*gameState.*round.*config.*WriteNegotiationInfraFailure.*",
            ),
            Match.stringLikeRegexp(
              ".*TIMEOUT.*SKIP.*NEGOTIATION.*MarkNegotiationInfraFailureNotReady.*MaxConcurrency.*IncrementNegotiationRound.*States.MathAdd.*EvaluateNegotiation.*ready.*NumericGreaterThanEqualsPath.*FinishNegotiation.*OrdersPhase.*InvokeOrdersTurn.*BedrockThrottlingError.*States.ALL.*WriteOrdersInfraFailure.*",
            ),
            Match.stringLikeRegexp(
              ".*harnessArn.*gameId.*power.*modelId.*gameState.*config.*WriteOrdersInfraFailure.*",
            ),
            Match.stringLikeRegexp(
              ".*TIMEOUT.*HOLD.*ORDERS.*MarkOrdersInfraFailureFallback.*MaxConcurrency.*AdjudicateOrders.*",
            ),
            Match.stringLikeRegexp(
              ".*adjudicate_movement.*orderResults.*WriteResolutionFrames.*InvokeNarratorTurn.*",
            ),
            Match.stringLikeRegexp(
              ".*RESOLUTION.*gameState\\.orderOutcomes.*BOARD_STATE.*InvokeNarratorTurn.*UpdateNarrativeSummary.*" +
                "BedrockThrottlingError.*States.ALL.*WriteNarratorInfraFailure.*",
            ),
            Match.stringLikeRegexp(".*harnessArn.*"),
            Match.stringLikeRegexp(
              ".*gameId.*gameState.*resolution.*previousSummary.*config.*UpdateNarrativeSummary.*" +
                "narratorTurn\\.narrativeSummary.*CheckNeedsRetreats.*" +
                "RETREAT.*SelectRetreatHarnesses.*CheckNeedsAdjustments.*WriteNarratorInfraFailure.*",
            ),
            Match.stringLikeRegexp(
              ".*NARRATOR.*TIMEOUT.*SKIP.*NARRATION.*" +
                "CheckNeedsAdjustments.*WINTER-ADJUSTMENT.*" +
                "SelectAdjustmentHarnesses.*MarkMidYear.*WriteRetreatsResolutionFrames.*CheckNeedsAdjustments.*",
            ),
            Match.stringLikeRegexp(
              ".*RESOLUTION.*gameState\\.orderOutcomes.*BOARD_STATE.*AdjudicateRetreats.*",
            ),
            Match.stringLikeRegexp(
              ".*adjudicate_retreats.*retreatResults.*RetreatTurns.*retreatSelection\\.items.*InvokeRetreatTurn.*WriteRetreatsInfraFailure.*",
            ),
            Match.stringLikeRegexp(
              ".*select_retreat_powers.*DiaryPhase.*AfterDiaryPhase.*harnesses.*InvokeDiaryTurn.*" +
                "BedrockThrottlingError.*States.ALL.*WriteDiaryInfraFailure.*",
            ),
            Match.stringLikeRegexp(
              ".*harnessArn.*gameId.*power.*modelId.*gameState.*config.*WriteDiaryInfraFailure.*",
            ),
            Match.stringLikeRegexp(".*TIMEOUT.*SKIP.*DIARY.*"),
            Match.stringLikeRegexp(
              ".*RESOLUTION.*gameState\\.orderOutcomes.*BOARD_STATE.*AdjudicateAdjustments.*WriteAdjustmentsResolutionFrames.*",
            ),
            Match.stringLikeRegexp(
              ".*adjudicate_adjustments.*buildResults.*BuildTurns.*adjustmentSelection\\.items.*InvokeBuildTurn.*WriteBuildsInfraFailure.*",
            ),
            Match.stringLikeRegexp(
              ".*select_adjustment_powers.*CheckWinCondition.*supplyCenters.*IsPresent.*MarkSoloVictory.*ComputeStandings.*",
            ),
            Match.stringLikeRegexp(
              ".*compute_standings.*MarkLastPowerStanding.*MarkTurnLimit.*WriteGameEnd.*",
            ),
            Match.stringLikeRegexp(
              ".*GAME_END.*gameEndReason.*standings\\.winners.*standings\\.standings.*",
            ),
          ]),
        ],
      }),
    });
  });
});
