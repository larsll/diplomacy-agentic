import { App } from "aws-cdk-lib";
import { Template } from "aws-cdk-lib/assertions";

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

    for (const stack of stage.applicationStacks) {
      expect(Template.fromStack(stack).toJSON().Resources ?? {}).toEqual({});
    }
  });
});
