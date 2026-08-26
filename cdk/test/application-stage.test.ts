import { App } from "aws-cdk-lib";
import { Match, Template } from "aws-cdk-lib/assertions";

import { AiDiplomacyStage } from "../lib/application-stage";

const STACK_NAMES = ["Data", "Engine", "Agent", "Orchestration", "Api", "Web"];

describe.each(["dev", "demo"] as const)("%s application stage", (stageName) => {
  test("contains all six stage-aware stacks", () => {
    const app = new App();
    const stage = new AiDiplomacyStage(app, stageName, {
      env: { account: "111111111111", region: "eu-central-1" },
      stageName,
    });

    expect(stage.applicationStacks).toHaveLength(6);
    expect(stage.applicationStacks.map((stack) => stack.stackName)).toEqual(
      STACK_NAMES.map((name) => `AiDiplomacy-${name}-${stageName}`),
    );
    expect(stage.applicationStacks.every((stack) => stack.deploymentStage === stageName)).toBe(
      true,
    );

    for (const stack of [stage.applicationStacks[5]]) {
      expect(Template.fromStack(stack).toJSON().Resources ?? {}).toEqual({});
    }
  });
});

describe.each(["dev", "demo"] as const)("%s data stack", (stageName) => {
  test("stores games and replay frames in on-demand composite-key tables", () => {
    const app = new App();
    const stage = new AiDiplomacyStage(app, stageName, {
      env: { account: "111111111111", region: "eu-central-1" },
      stageName,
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

describe.each(["dev", "demo"] as const)("%s game creation infrastructure", (stageName) => {
  test("starts games through a stub state machine", () => {
    const app = new App();
    const stage = new AiDiplomacyStage(app, stageName, {
      env: { account: "111111111111", region: "eu-central-1" },
      stageName,
    });

    const orchestrationTemplate = Template.fromStack(stage.applicationStacks[3]);
    const apiTemplate = Template.fromStack(stage.applicationStacks[4]);

    orchestrationTemplate.resourceCountIs("AWS::StepFunctions::StateMachine", 1);
    apiTemplate.resourceCountIs("AWS::Lambda::Function", 1);
    apiTemplate.hasResourceProperties("AWS::Lambda::Function", {
      Handler: "api.create_game.lambda_handler",
      Runtime: "python3.14",
    });
  });
});

describe.each(["dev", "demo"] as const)("%s agent infrastructure", (stageName) => {
  test("scopes adapter model access to the curated catalog", () => {
    const app = new App();
    const stage = new AiDiplomacyStage(app, stageName, {
      env: { account: "111111111111", region: "eu-central-1" },
      stageName,
    });
    const template = Template.fromStack(stage.applicationStacks[2]);

    template.resourceCountIs("AWS::Lambda::Function", 1);
    template.hasResourceProperties("AWS::Lambda::Function", {
      Handler: "agents.handler.lambda_handler",
      Runtime: "python3.14",
    });
    template.hasResourceProperties("AWS::IAM::Policy", {
      PolicyDocument: {
        Statement: [
          {
            Action: ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
            Effect: "Allow",
            Resource: Match.arrayWith(
              ["anthropic.claude-sonnet-5", "anthropic.claude-haiku-4-5", "amazon.nova-pro"].map(
                (modelId) =>
                  Match.objectLike({
                    "Fn::Join": [
                      "",
                      Match.arrayWith([Match.stringLikeRegexp(`foundation-model/${modelId}$`)]),
                    ],
                  }),
              ),
            ),
          },
        ],
      },
    });
  });
});

describe.each(["dev", "demo"] as const)("%s game initialization workflow", (stageName) => {
  test("initializes the board through the deterministic engine", () => {
    const app = new App();
    const stage = new AiDiplomacyStage(app, stageName, {
      env: { account: "111111111111", region: "eu-central-1" },
      stageName,
    });
    const engineTemplate = Template.fromStack(stage.applicationStacks[1]);
    const orchestrationTemplate = Template.fromStack(stage.applicationStacks[3]);

    engineTemplate.resourceCountIs("AWS::Lambda::Function", 1);
    engineTemplate.hasResourceProperties("AWS::Lambda::Function", {
      PackageType: "Image",
    });
    orchestrationTemplate.hasResourceProperties("AWS::StepFunctions::StateMachine", {
      DefinitionString: Match.objectLike({
        "Fn::Join": [
          "",
          Match.arrayWith([
            Match.stringLikeRegexp(".*InitializeBoard.*\\$\\.gameState.*"),
            Match.stringLikeRegexp('.*"action":"initialize".*WriteInitialBoardState.*'),
            Match.stringLikeRegexp(".*FRAME#00001.*BOARD_STATE.*"),
          ]),
        ],
      }),
    });
  });
});
