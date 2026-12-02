import { join } from "node:path";

import { App } from "aws-cdk-lib";
import { Match, Template } from "aws-cdk-lib/assertions";

import { AiDiplomacyStage } from "../lib/application-stage";

const STACK_NAMES = ["Data", "Engine", "Agent", "Orchestration", "Api", "Web"];
// Keeps these tests independent of config/default-game-config.json, which is deployment data,
// not test fixture data, and changes independently of what these tests need to assert.
const TEST_GAME_CONFIG_PATH = join(__dirname, "fixtures/test-game-config.json");

interface StateMachineState {
  ItemSelector?: Record<string, unknown>;
  Parameters?: Record<string, unknown>;
  ResultPath?: string;
  Next?: string;
  Choices?: unknown[];
  Default?: string;
}

function stateMachineStates(template: Template): Record<string, StateMachineState> {
  const resources = template.toJSON().Resources as Record<
    string,
    {
      Type?: string;
      Properties?: {
        DefinitionString?: { "Fn::Join"?: [string, unknown[]] };
      };
    }
  >;
  const definition = Object.values(resources).find(
    (resource) => resource.Type === "AWS::StepFunctions::StateMachine",
  )?.Properties?.DefinitionString;
  if (!definition?.["Fn::Join"]) throw new Error("State machine definition not found");

  const [, fragments] = definition["Fn::Join"];
  return (
    JSON.parse(
      fragments.map((fragment) => (typeof fragment === "string" ? fragment : "RESOURCE")).join(""),
    ) as { States: Record<string, StateMachineState> }
  ).States;
}

describe.each(["dev", "prod"] as const)("%s application stage", (namespace) => {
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

describe.each(["dev", "prod"] as const)("%s data stack", (namespace) => {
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

describe.each(["dev", "prod"] as const)("%s game creation infrastructure", (namespace) => {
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
    apiTemplate.resourceCountIs("AWS::Lambda::Function", 7);
    apiTemplate.hasResourceProperties("AWS::Lambda::Function", {
      Handler: "api.create_game.lambda_handler",
      Runtime: "python3.14",
      TracingConfig: { Mode: "Active" },
    });
    apiTemplate.hasResourceProperties("AWS::ApiGateway::Stage", {
      StageName: namespace,
      TracingEnabled: true,
    });
    apiTemplate.resourceCountIs("AWS::XRay::SamplingRule", 0);
    apiTemplate.resourceCountIs("AWS::Cognito::UserPool", 1);
    apiTemplate.resourceCountIs("AWS::ApiGateway::RestApi", 1);
    apiTemplate.hasResourceProperties("AWS::ApiGateway::RestApi", { MinimumCompressionSize: 1024 });
    for (const handler of ["api.get_game.lambda_handler", "api.get_frames.lambda_handler"]) {
      apiTemplate.hasResourceProperties("AWS::Lambda::Function", {
        Handler: handler,
        MemorySize: 1024,
      });
    }
  });

  test("provisions exactly the two application groups (issue 118)", () => {
    const app = new App();
    const stage = new AiDiplomacyStage(app, namespace, {
      env: { account: "111111111111", region: "eu-central-1" },
      namespace,
      bundlePythonDependencies: false,
      gameConfigPath: TEST_GAME_CONFIG_PATH,
    });

    const apiTemplate = Template.fromStack(stage.applicationStacks[4]);
    // Exactly two Cognito groups, named GameCreators and GameViewers — no self-signup,
    // no admin UI, no extra groups are introduced.
    apiTemplate.resourceCountIs("AWS::Cognito::UserPoolGroup", 2);
    // `GroupName` is the actual Cognito group name that appears in the user's
    // `cognito:groups` claim; it must match the constants in `lib/api/authz.py`
    // and `web/src/auth.ts`.
    apiTemplate.hasResourceProperties("AWS::Cognito::UserPoolGroup", {
      GroupName: "GameCreators",
    });
    apiTemplate.hasResourceProperties("AWS::Cognito::UserPoolGroup", {
      GroupName: "GameViewers",
    });
  });

  test("gives every status-reconciling handler the frames table for finalize_game", () => {
    const app = new App();
    const stage = new AiDiplomacyStage(app, namespace, {
      env: { account: "111111111111", region: "eu-central-1" },
      namespace,
      bundlePythonDependencies: false,
      gameConfigPath: TEST_GAME_CONFIG_PATH,
    });

    const apiTemplate = Template.fromStack(stage.applicationStacks[4]);

    for (const handler of ["api.list_games.lambda_handler", "api.get_game.lambda_handler"]) {
      apiTemplate.hasResourceProperties("AWS::Lambda::Function", {
        Handler: handler,
        Environment: {
          Variables: Match.objectLike({ FRAMES_TABLE_NAME: Match.anyValue() }),
        },
      });
    }
  });

  test("passes the optional HUNG threshold to every status-reconciling handler", () => {
    const handlers = [
      "api.list_games.lambda_handler",
      "api.get_game.lambda_handler",
      "api.abort_game.lambda_handler",
      "api.delete_game.lambda_handler",
    ];
    const templateFor = (hungAfterSeconds?: number) =>
      Template.fromStack(
        new AiDiplomacyStage(new App(), namespace, {
          env: { account: "111111111111", region: "eu-central-1" },
          namespace,
          bundlePythonDependencies: false,
          gameConfigPath: TEST_GAME_CONFIG_PATH,
          hungAfterSeconds,
        }).applicationStacks[4],
      );

    for (const handler of handlers) {
      templateFor(60).hasResourceProperties("AWS::Lambda::Function", {
        Handler: handler,
        Environment: { Variables: Match.objectLike({ HUNG_AFTER_SECONDS: "60" }) },
      });
      templateFor().hasResourceProperties("AWS::Lambda::Function", {
        Handler: handler,
        Environment: {
          Variables: Match.not(Match.objectLike({ HUNG_AFTER_SECONDS: Match.anyValue() })),
        },
      });
    }
  });

  test("lets abort and delete stop an execution, and abort read the frames", () => {
    const app = new App();
    const stage = new AiDiplomacyStage(app, namespace, {
      env: { account: "111111111111", region: "eu-central-1" },
      namespace,
      bundlePythonDependencies: false,
      gameConfigPath: TEST_GAME_CONFIG_PATH,
    });
    const apiTemplate = Template.fromStack(stage.applicationStacks[4]);
    const policies = Object.values(
      apiTemplate.findResources("AWS::IAM::Policy") as Record<
        string,
        {
          Properties: {
            Roles?: { Ref?: string }[];
            PolicyDocument: { Statement: { Action: string | string[] }[] };
          };
        }
      >,
    );
    const actionsOf = (rolePrefix: string) =>
      policies
        .filter((policy) =>
          policy.Properties.Roles?.some((role) => role.Ref?.startsWith(rolePrefix)),
        )
        .flatMap((policy) => policy.Properties.PolicyDocument.Statement)
        .flatMap((statement) => statement.Action);

    expect(actionsOf("AbortGameServiceRole")).toEqual(
      expect.arrayContaining([
        "dynamodb:Query",
        "states:DescribeExecution",
        "states:StopExecution",
      ]),
    );
    expect(actionsOf("DeleteGameServiceRole")).toEqual(
      expect.arrayContaining(["states:DescribeExecution", "states:StopExecution"]),
    );
  });
});

describe.each(["dev", "prod"] as const)("%s web hosting infrastructure", (namespace) => {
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
    // Preseed the Route53 hosted zone lookup so the test is deterministic
    app.node.setContext("route53:findHostedZone/example.com", {
      Id: "Z0123456789ABCDEF",
      Name: "example.com.",
    });
    const stage = new AiDiplomacyStage(app, namespace, {
      env: { account: "111111111111", region: "eu-central-1" },
      namespace,
      bundlePythonDependencies: false,
      gameConfigPath: TEST_GAME_CONFIG_PATH,
      webDomainName: "example.com",
    });
    const webTemplate = Template.fromStack(stage.applicationStacks[5]);
    const apiTemplate = Template.fromStack(stage.applicationStacks[4]);

    webTemplate.hasResourceProperties("AWS::CloudFront::Distribution", {
      DistributionConfig: {
        Aliases: [`diplomacy-${namespace}.example.com`],
        ViewerCertificate: Match.objectLike({
          AcmCertificateArn: Match.anyValue(),
        }),
      },
    });
    webTemplate.resourceCountIs("AWS::Route53::RecordSet", 2);
    webTemplate.hasOutput("SiteUrl", { Value: `https://diplomacy-${namespace}.example.com` });

    apiTemplate.hasResourceProperties("AWS::Lambda::Function", {
      Environment: {
        Variables: Match.objectLike({
          ALLOWED_ORIGINS: `https://diplomacy-${namespace}.example.com,http://localhost:5173`,
        }),
      },
    });
    apiTemplate.hasResourceProperties("AWS::Cognito::UserPoolClient", {
      CallbackURLs: Match.arrayWith([
        Match.stringLikeRegexp("^https://diplomacy-.*\\.example\\.com$"),
        "http://localhost:5173",
      ]),
      LogoutURLs: Match.arrayWith([
        Match.stringLikeRegexp("^https://diplomacy-.*\\.example\\.com$"),
        "http://localhost:5173",
      ]),
    });
  });
});

describe.each(["dev", "prod"] as const)("%s agent infrastructure", (namespace) => {
  test("scopes adapter model access to the curated catalog", () => {
    const app = new App();
    const stage = new AiDiplomacyStage(app, namespace, {
      env: { account: "111111111111", region: "eu-central-1" },
      namespace,
      bundlePythonDependencies: false,
      gameConfigPath: TEST_GAME_CONFIG_PATH,
    });
    const template = Template.fromStack(stage.applicationStacks[2]);

    template.resourceCountIs("AWS::IAM::Policy", 1);
    template.resourceCountIs("AWS::Lambda::Function", 0);
    template.hasResourceProperties("AWS::IAM::Policy", {
      PolicyDocument: {
        Statement: Match.arrayWith([
          {
            Action: [
              "ecr:BatchCheckLayerAvailability",
              "ecr:GetDownloadUrlForLayer",
              "ecr:BatchGetImage",
            ],
            Effect: "Allow",
            Resource: Match.anyValue(),
          },
          {
            Action: "ecr:GetAuthorizationToken",
            Effect: "Allow",
            Resource: "*",
          },
          {
            Action: ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
            Effect: "Allow",
            Resource: Match.arrayWith([
              Match.objectLike({
                "Fn::Join": [
                  "",
                  Match.arrayWith([
                    Match.stringLikeRegexp("bedrock:\\*::foundation-model/anthropic\\..*"),
                  ]),
                ],
              }),
              Match.objectLike({
                "Fn::Join": [
                  "",
                  Match.arrayWith([Match.stringLikeRegexp("inference-profile/eu\\..*")]),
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
        ]),
      },
    });
  });

  test("provisions session-backed direct AgentCore Runtime resources", () => {
    const app = new App();
    const stage = new AiDiplomacyStage(app, namespace, {
      env: { account: "111111111111", region: "eu-central-1" },
      namespace,
      bundlePythonDependencies: false,
      gameConfigPath: TEST_GAME_CONFIG_PATH,
    });
    const template = Template.fromStack(stage.applicationStacks[2]);

    template.resourceCountIs("AWS::BedrockAgentCore::Memory", 1);
    template.resourceCountIs("AWS::BedrockAgentCore::Harness", 0);
    template.resourceCountIs("AWS::BedrockAgentCore::Runtime", 8);
    template.hasResource("AWS::BedrockAgentCore::Runtime", {
      DependsOn: Match.arrayWith([Match.stringLikeRegexp("^RuntimeRoleDefaultPolicy.*")]),
      Properties: Match.objectLike({
        AgentRuntimeName: Match.stringLikeRegexp("FRANCE$"),
      }),
    });
    template.hasResourceProperties("AWS::BedrockAgentCore::Runtime", {
      AgentRuntimeName: Match.stringLikeRegexp("FRANCE$"),
      NetworkConfiguration: { NetworkMode: "PUBLIC" },
      ProtocolConfiguration: "HTTP",
      AgentRuntimeArtifact: {
        ContainerConfiguration: { ContainerUri: Match.anyValue() },
      },
      EnvironmentVariables: {
        DIPLOMACY_MEMORY_ID: Match.anyValue(),
        DIPLOMACY_MODEL_ID: "global.anthropic.claude-sonnet-5",
        DIPLOMACY_ROLE: "FRANCE",
        DIPLOMACY_TOOL_NAMES: "submit_orders,send_messages,end_negotiation,diary_entry",
      },
    });
  });

  test("provisions a fixed-model narrator Runtime distinct from power Runtimes", () => {
    const app = new App();
    const stage = new AiDiplomacyStage(app, namespace, {
      env: { account: "111111111111", region: "eu-central-1" },
      namespace,
      bundlePythonDependencies: false,
      gameConfigPath: TEST_GAME_CONFIG_PATH,
    });
    const template = Template.fromStack(stage.applicationStacks[2]);

    template.hasResourceProperties("AWS::BedrockAgentCore::Runtime", {
      AgentRuntimeName: Match.stringLikeRegexp("NARRATOR$"),
      EnvironmentVariables: {
        DIPLOMACY_MEMORY_ID: Match.anyValue(),
        DIPLOMACY_MODEL_ID: "global.anthropic.claude-haiku-5-5",
        DIPLOMACY_MODEL_PROVIDER: "bedrock-runtime",
        DIPLOMACY_ROLE: "NARRATOR",
        DIPLOMACY_TOOL_NAMES: "narrate",
      },
    });
  });
});

describe.each(["dev", "prod"] as const)("%s game initialization workflow", (namespace) => {
  test("retries Lambda-initializing 409s on every Lambda task", () => {
    const app = new App();
    const stage = new AiDiplomacyStage(app, namespace, {
      env: { account: "111111111111", region: "eu-central-1" },
      namespace,
      bundlePythonDependencies: false,
      gameConfigPath: TEST_GAME_CONFIG_PATH,
    });
    const orchestrationTemplate = Template.fromStack(stage.applicationStacks[3]);

    type AnyState = {
      Type?: string;
      Retry?: { ErrorEquals: string[] }[];
      ItemProcessor?: { States: Record<string, AnyState> };
      Iterator?: { States: Record<string, AnyState> };
      Branches?: { States: Record<string, AnyState> }[];
    };
    const tasks: [string, AnyState][] = [];
    const collect = (states: Record<string, AnyState>) => {
      for (const [name, state] of Object.entries(states)) {
        if (state.Type === "Task") tasks.push([name, state]);
        if (state.ItemProcessor) collect(state.ItemProcessor.States);
        if (state.Iterator) collect(state.Iterator.States);
        state.Branches?.forEach((branch) => collect(branch.States));
      }
    };
    collect(stateMachineStates(orchestrationTemplate) as Record<string, AnyState>);

    expect(tasks.map(([name]) => name)).toContain("InitializeBoard");
    expect(tasks.length).toBe(30);
    for (const [name, state] of tasks) {
      const retriers = (state.Retry ?? []).filter((retry) =>
        retry.ErrorEquals.includes("Lambda.CodeArtifactUserPendingException"),
      );
      expect({ name, retriers }).toEqual({
        name,
        retriers: [
          {
            ErrorEquals: ["Lambda.CodeArtifactUserPendingException"],
            IntervalSeconds: 5,
            MaxAttempts: 6,
            BackoffRate: 2,
          },
        ],
      });
    }
  });

  test("catch-written degraded frames report the throttling attempts that failed (retries live in the turn Lambda)", () => {
    const app = new App();
    const stage = new AiDiplomacyStage(app, namespace, {
      env: { account: "111111111111", region: "eu-central-1" },
      namespace,
      bundlePythonDependencies: false,
      gameConfigPath: TEST_GAME_CONFIG_PATH,
    });
    const orchestrationTemplate = Template.fromStack(stage.applicationStacks[3]);

    type TelemetryState = {
      Type?: string;
      TimeoutSeconds?: number;
      Retry?: { ErrorEquals: string[]; MaxAttempts: number }[];
      Catch?: { ErrorEquals: string[]; Next: string }[];
      Parameters?: { infraFailure?: Record<string, unknown> };
      ItemProcessor?: { States: Record<string, TelemetryState> };
      Iterator?: { States: Record<string, TelemetryState> };
    };
    const tasks: [string, TelemetryState][] = [];
    const collect = (states: Record<string, TelemetryState>) => {
      for (const [name, state] of Object.entries(states)) {
        if (state.Type === "Task") tasks.push([name, state]);
        if (state.ItemProcessor) collect(state.ItemProcessor.States);
        if (state.Iterator) collect(state.Iterator.States);
      }
    };
    collect(stateMachineStates(orchestrationTemplate));

    // The turn Lambda retries throttling itself, so no state may also retry it in Step Functions
    // (that would drop the failed attempts from the frame's failedCallCount).
    const throttlingRetries = tasks.flatMap(([, state]) =>
      (state.Retry ?? []).filter((retry) => retry.ErrorEquals.includes("BedrockThrottlingError")),
    );
    expect(throttlingRetries).toEqual([]);

    const turnTasks = tasks.filter(([name]) => /^Invoke.*Turn$/.test(name));
    expect(turnTasks.map(([name]) => name)).toHaveLength(7);
    for (const [name, state] of turnTasks) {
      expect({ name, timeout: state.TimeoutSeconds }).toEqual({ name, timeout: 620 });
    }

    // Every model-invoking Task catches whatever remains (including a task timeout) into a
    // degraded-frame writer, and the Lambda's own timeout leaves the task timeout as margin.
    const infraFailureNames = new Set(
      tasks.map(([name]) => name).filter((name) => /^Write.*InfraFailure$/.test(name)),
    );
    for (const [name, state] of turnTasks) {
      expect({ name, catches: state.Catch?.map((c) => c.ErrorEquals) }).toEqual({
        name,
        catches: [["States.ALL"]],
      });
      expect(infraFailureNames.has(state.Catch?.[0]?.Next ?? "")).toBe(true);
    }
    expect(new Set(turnTasks.map(([, state]) => state.Catch?.[0]?.Next)).size).toBe(7);
    const turnLambdaTimeouts = Object.values(
      orchestrationTemplate.findResources("AWS::Lambda::Function", {
        Properties: { Handler: Match.stringLikeRegexp("^agents\\.harness_bridge\\.") },
      }),
    ).map((resource) => (resource.Properties as { Timeout: number }).Timeout);
    expect(turnLambdaTimeouts).toHaveLength(6);
    expect(turnLambdaTimeouts.every((timeout) => timeout === 600)).toBe(true);

    const infraFailures = tasks.filter(([name]) => /^Write.*InfraFailure$/.test(name));
    expect(infraFailures.map(([name]) => name)).toHaveLength(7);
    for (const [name, state] of infraFailures) {
      const telemetry = state.Parameters?.infraFailure;
      expect({
        name,
        errorType: telemetry?.["errorType.$"],
        attempts: telemetry?.retryAttempts,
      }).toEqual({
        name,
        errorType: "$.error.Error",
        attempts: 4,
      });
      expect(name === "WriteNarratorInfraFailure" ? undefined : "$.modelId").toBe(
        telemetry?.["modelId.$"],
      );
      expect(name === "WriteNarratorInfraFailure" ? undefined : "$.provider").toBe(
        telemetry?.["provider.$"],
      );
    }
  });

  test("initializes the board and invokes all seven national Runtimes", () => {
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
      Handler: "orchestration.budget_stop.lambda_handler",
      Runtime: "python3.14",
      Timeout: 30,
    });
    orchestrationTemplate.hasResourceProperties("AWS::Lambda::Function", {
      Handler: "orchestration.immobilized_check.lambda_handler",
      Runtime: "python3.14",
      Timeout: 30,
    });
    orchestrationTemplate.hasResourceProperties("AWS::Lambda::Function", {
      Handler: "agents.harness_bridge.negotiation_turn_handler",
      Runtime: "python3.14",
      Timeout: 600,
    });
    orchestrationTemplate.hasResourceProperties("AWS::Lambda::Function", {
      Handler: "agents.harness_bridge.orders_turn_handler",
      Runtime: "python3.14",
      Timeout: 600,
      Environment: {
        Variables: Match.objectLike({
          ENGINE_FUNCTION_NAME: Match.anyValue(),
        }),
      },
    });
    orchestrationTemplate.hasResourceProperties("AWS::Lambda::Function", {
      Handler: "agents.harness_bridge.retreats_turn_handler",
      Runtime: "python3.14",
      Timeout: 600,
      Environment: {
        Variables: Match.objectLike({
          ENGINE_FUNCTION_NAME: Match.anyValue(),
        }),
      },
    });
    orchestrationTemplate.hasResourceProperties("AWS::Lambda::Function", {
      Handler: "agents.harness_bridge.builds_turn_handler",
      Runtime: "python3.14",
      Timeout: 600,
      Environment: {
        Variables: Match.objectLike({
          ENGINE_FUNCTION_NAME: Match.anyValue(),
        }),
      },
    });
    orchestrationTemplate.hasResourceProperties("AWS::Lambda::Function", {
      Handler: "agents.harness_bridge.narrator_turn_handler",
      Runtime: "python3.14",
      Timeout: 600,
    });
    orchestrationTemplate.hasResourceProperties("AWS::Lambda::Function", {
      Handler: "agents.harness_bridge.diary_turn_handler",
      Runtime: "python3.14",
      Timeout: 600,
    });
    orchestrationTemplate.hasResourceProperties("AWS::IAM::Policy", {
      PolicyDocument: {
        Statement: Match.arrayWith([
          {
            Action: "bedrock-agentcore:InvokeAgentRuntime",
            Effect: "Allow",
            Resource: Match.arrayWith([
              Match.objectLike({
                "Fn::ImportValue": Match.stringLikeRegexp("RuntimeArn"),
              }),
              Match.objectLike({
                "Fn::Join": ["", Match.arrayWith(["/runtime-endpoint/DEFAULT"])],
              }),
            ]),
          },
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
            Action: Match.arrayWith(["dynamodb:UpdateItem", "dynamodb:TransactWriteItems"]),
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
    // BudgetStop finalizes the game, which queries its frames: it needs Query, not just writes.
    const budgetStopPolicy = Object.values(
      orchestrationTemplate.findResources("AWS::IAM::Policy") as Record<
        string,
        {
          Properties: {
            Roles?: { Ref?: string }[];
            PolicyDocument: { Statement: { Action: string | string[] }[] };
          };
        }
      >,
    ).find((policy) =>
      policy.Properties.Roles?.some((role) => role.Ref?.startsWith("BudgetStopServiceRole")),
    );
    const budgetStopActions = (budgetStopPolicy?.Properties.PolicyDocument.Statement ?? []).flatMap(
      (statement) => statement.Action,
    );
    expect(budgetStopActions).toEqual(
      expect.arrayContaining(["dynamodb:Query", "dynamodb:BatchWriteItem", "dynamodb:GetItem"]),
    );
    const ordersTurnPolicy = Object.values(
      orchestrationTemplate.findResources("AWS::IAM::Policy") as Record<
        string,
        {
          Properties: {
            Roles?: { Ref?: string }[];
            PolicyDocument: { Statement: { Action: string | string[] }[] };
          };
        }
      >,
    ).find((policy) =>
      policy.Properties.Roles?.some((role) => role.Ref?.startsWith("OrdersTurnServiceRole")),
    );
    const ordersTurnActions = (ordersTurnPolicy?.Properties.PolicyDocument.Statement ?? []).flatMap(
      (statement) => statement.Action,
    );
    expect(ordersTurnActions).toEqual(
      expect.arrayContaining(["dynamodb:Query", "dynamodb:BatchWriteItem"]),
    );
    // BuildsTurn checks whether the diary was already shown, which queries the frames table.
    const buildsTurnPolicy = Object.values(
      orchestrationTemplate.findResources("AWS::IAM::Policy") as Record<
        string,
        {
          Properties: {
            Roles?: { Ref?: string }[];
            PolicyDocument: { Statement: { Action: string | string[] }[] };
          };
        }
      >,
    ).find((policy) =>
      policy.Properties.Roles?.some((role) => role.Ref?.startsWith("BuildsTurnServiceRole")),
    );
    const buildsTurnActions = (buildsTurnPolicy?.Properties.PolicyDocument.Statement ?? []).flatMap(
      (statement) => statement.Action,
    );
    expect(buildsTurnActions).toEqual(
      expect.arrayContaining(["dynamodb:Query", "dynamodb:BatchWriteItem"]),
    );
    orchestrationTemplate.hasResourceProperties("AWS::StepFunctions::StateMachine", {
      LoggingConfiguration: {
        Level: "ALL",
        IncludeExecutionData: true,
      },
      TracingConfiguration: {
        Enabled: true,
      },
    });
    orchestrationTemplate.resourceCountIs("AWS::XRay::SamplingRule", 0);
    const states = stateMachineStates(orchestrationTemplate);
    for (const [capture, adjudicate, write] of [
      ["CaptureMovementResolutionPhase", "AdjudicateOrders", "WriteResolutionFrames"],
      ["CaptureRetreatsResolutionPhase", "AdjudicateRetreats", "WriteRetreatsResolutionFrames"],
      [
        "CaptureAdjustmentsResolutionPhase",
        "AdjudicateAdjustments",
        "WriteAdjustmentsResolutionFrames",
      ],
    ]) {
      expect(states[capture]).toMatchObject({
        Parameters: { "phase.$": "$.gameState.phase" },
        ResultPath: "$.resolutionPhase",
        Next: adjudicate,
      });
      expect(states[write]).toMatchObject({
        Parameters: {
          frames: [
            { type: "RESOLUTION", "phase.$": "$.resolutionPhase.phase" },
            { type: "BOARD_STATE", "phase.$": "$.gameState.phase" },
          ],
        },
      });
    }
    // Eliminations are labelled with the Winter phase that caused them and precede the
    // adjustments RESOLUTION/BOARD_STATE frames, so the Winter replay group still ends on its
    // own RESOLUTION frame.
    expect(states.AdjudicateAdjustments).toMatchObject({ Next: "SelectActivePowers" });
    expect(states.UpdateActiveRuntimes).toMatchObject({ Next: "WriteAdjustmentsResolutionFrames" });
    expect(states.WriteAdjustmentsResolutionFrames).toMatchObject({ Next: "BuildsDiaryPhase" });
    // Only Spring/Fall are checked, after DiaryPhase; Winter goes straight to CheckSpend because its
    // window holds only the builds diary. An abort ends the execution.
    expect(states.CheckImmobilizedSeason).toMatchObject({
      Next: "ContinueAfterImmobilizedCheckSeason",
      Catch: [{ ErrorEquals: ["States.ALL"], Next: "CheckNeedsAdjustments" }],
    });
    expect(states.ContinueAfterImmobilizedCheckSeason).toMatchObject({
      Choices: [
        { Variable: "$.immobilityCheck.aborted", BooleanEquals: true, Next: "GameAborted" },
      ],
      Default: "CheckNeedsAdjustments",
    });
    expect(states.MarkYearEnd).toMatchObject({ Next: "CheckSpend" });
    expect(states.CheckImmobilizedWinter).toBeUndefined();
    expect(states.ContinueAfterImmobilizedCheckWinter).toBeUndefined();
    expect(states.GameAborted).toMatchObject({ Type: "Succeed" });
    expect(JSON.stringify(states.WriteEliminationFrame)).toContain("$.resolutionPhase.phase");
    // Eliminated powers leave $.runtimes, so the negotiation gate must tolerate absent slots.
    const negotiationGate = JSON.stringify(states.EvaluateNegotiation);
    expect(negotiationGate).toContain('"Variable":"$.negotiationTurns[6]","IsPresent":false');
    expect(states.OrdersPhase?.ItemSelector).toMatchObject({
      "negotiationRound.$": "$.negotiation.round",
    });
    expect(JSON.stringify(states.OrdersPhase)).toContain(
      '"negotiationRound.$":"$.negotiationRound"',
    );
  });

  test("wires the game-ending checks, budget stop and negotiation loop in order", () => {
    const app = new App();
    const stage = new AiDiplomacyStage(app, namespace, {
      env: { account: "111111111111", region: "eu-central-1" },
      namespace,
      bundlePythonDependencies: false,
      gameConfigPath: TEST_GAME_CONFIG_PATH,
    });
    const states = stateMachineStates(Template.fromStack(stage.applicationStacks[3]));
    const powers = ["AUSTRIA", "ENGLAND", "FRANCE", "GERMANY", "ITALY", "RUSSIA", "TURKEY"];

    // Choice order is the precedence: a solo victory beats a last-power-standing finish, and both
    // beat the turn limit. A game that reaches none of them advances the turn.
    const winChoices = (states.CheckWinCondition?.Choices ?? []) as Record<string, unknown>[];
    expect(winChoices).toHaveLength(3);
    expect(winChoices[0]?.Next).toBe("MarkSoloVictory");
    expect(
      ((winChoices[0]?.Or ?? []) as { Variable: string; IsPresent: boolean }[])
        .map((rule) => rule.IsPresent && rule.Variable)
        .sort(),
    ).toEqual(powers.map((power) => `$.gameState.supplyCenters.${power}[17]`));
    expect(winChoices.slice(1)).toEqual([
      { Variable: "$.activePowers.soloWinner", IsPresent: true, Next: "MarkLastPowerStanding" },
      {
        Variable: "$.turnState.turn",
        NumericGreaterThanEqualsPath: "$.config.timing.maxGameTurns",
        Next: "MarkTurnLimit",
      },
    ]);
    expect(states.CheckWinCondition?.Default).toBe("IncrementTurn");
    for (const [state, reason] of [
      ["MarkSoloVictory", "SOLO_VICTORY"],
      ["MarkLastPowerStanding", "LAST_POWER_STANDING"],
      ["MarkTurnLimit", "TURN_LIMIT"],
    ]) {
      expect(states[state]).toMatchObject({
        Result: reason,
        ResultPath: "$.gameEndReason",
        Next: "ComputeStandings",
      });
    }
    expect(states.ComputeStandings).toMatchObject({ Next: "WriteGameEnd" });
    expect(states.WriteGameEnd).toMatchObject({ End: true });
    expect(states.IncrementTurn).toMatchObject({
      Parameters: { "turn.$": "States.MathAdd($.turnState.turn, 1)", yearEnd: false },
      ResultPath: "$.turnState",
      Next: "MarkSeasonNarrator",
    });

    // The budget stop is checked before the year-end win check, so an exhausted budget wins.
    expect(states.MarkYearEnd).toMatchObject({
      Result: true,
      ResultPath: "$.turnState.yearEnd",
      Next: "CheckSpend",
    });
    expect(states.CheckSpend).toMatchObject({ Next: "ContinueAfterSpendCheck" });
    expect(states.ContinueAfterSpendCheck).toMatchObject({
      Choices: [
        { Variable: "$.spendCheck.budgetStopped", BooleanEquals: true, Next: "BudgetStopped" },
        { Variable: "$.turnState.yearEnd", BooleanEquals: true, Next: "CheckWinCondition" },
      ],
      Default: "MarkSeasonNarrator",
    });
    expect(states.BudgetStopped).toMatchObject({ Type: "Succeed" });
    expect(states.CheckNeedsAdjustments).toMatchObject({ Default: "CheckSpend" });

    // Negotiation repeats until every active power is ready or the round limit is reached.
    expect(states.NegotiationTurns).toMatchObject({ Next: "EvaluateNegotiation" });
    // Each turn ends by reducing its item state to the readiness flag, so the Map result does not
    // carry a copy of the game state per power - on the success path and the Catch path alike.
    const turnStates = (
      states.NegotiationTurns as {
        ItemProcessor: { States: Record<string, Record<string, unknown>> };
      }
    ).ItemProcessor.States;
    expect(turnStates.KeepNegotiationReadiness).toMatchObject({
      Type: "Pass",
      Parameters: { "ready.$": "$.result.ready" },
      End: true,
    });
    expect(turnStates.InvokeNegotiationTurn).toMatchObject({ Next: "KeepNegotiationReadiness" });
    expect(turnStates.MarkNegotiationInfraFailureNotReady).toMatchObject({
      Next: "KeepNegotiationReadiness",
    });
    const negotiationChoices = (states.EvaluateNegotiation?.Choices ?? []) as Record<
      string,
      unknown
    >[];
    expect(negotiationChoices).toHaveLength(2);
    expect(negotiationChoices[0]).toMatchObject({ Next: "FinishNegotiation" });
    expect(negotiationChoices[0]?.And).toEqual(
      powers.map((_, index) => ({
        Or: [
          { Variable: `$.negotiationTurns[${index}]`, IsPresent: false },
          { Variable: `$.negotiationTurns[${index}].ready`, BooleanEquals: true },
        ],
      })),
    );
    expect(negotiationChoices[1]).toEqual({
      Variable: "$.negotiation.round",
      NumericGreaterThanEqualsPath: "$.config.timing.maxNegotiationRounds",
      Next: "FinishNegotiation",
    });
    expect(states.EvaluateNegotiation?.Default).toBe("IncrementNegotiationRound");
    expect(states.IncrementNegotiationRound).toMatchObject({
      Parameters: { "round.$": "States.MathAdd($.negotiation.round, 1)" },
      ResultPath: "$.negotiation",
      Next: "NegotiationTurns",
    });
    expect(states.FinishNegotiation).toMatchObject({ Next: "OrdersPhase" });
  });
});
