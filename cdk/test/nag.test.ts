import { join } from "node:path";

import { App, Stack } from "aws-cdk-lib";
import * as s3 from "aws-cdk-lib/aws-s3";

import { AiDiplomacyStage } from "../lib/application-stage";
import { enableNagChecks } from "../lib/nag";

const TEST_GAME_CONFIG_PATH = join(__dirname, "fixtures/test-game-config.json");

describe("cdk-nag AWS Solutions checks", () => {
  test.each(["dev", "prod"] as const)("%s application stage has no unaccepted findings", (ns) => {
    const app = new App();
    new AiDiplomacyStage(app, ns, {
      env: { account: "111111111111", region: "eu-central-1" },
      namespace: ns,
      retain: ns === "prod",
      bundlePythonDependencies: false,
      gameConfigPath: TEST_GAME_CONFIG_PATH,
    });
    enableNagChecks(app);

    // Synthesis throws with the report when any finding is not covered by NAG_EXCEPTIONS.
    expect(() => app.synth()).not.toThrow();
  });

  test("optional custom domain and external providers have no unaccepted findings", () => {
    const app = new App();
    new AiDiplomacyStage(app, "dev", {
      env: { account: "111111111111", region: "eu-central-1" },
      namespace: "dev",
      bundlePythonDependencies: false,
      gameConfigPath: TEST_GAME_CONFIG_PATH,
      webDomainName: "example.com",
      externalProviders: { "ollama-cloud": {} },
    });
    enableNagChecks(app);

    expect(() => app.synth()).not.toThrow();
  });

  // Guards against the checks silently not running: cdk-nag 3 ignores a pack that is constructed
  // but not registered through Validations.
  test("fails synthesis for a non-compliant resource", () => {
    const app = new App();
    new s3.Bucket(new Stack(app, "Probe"), "Bucket");
    enableNagChecks(app);

    expect(() => app.synth()).toThrow(/Validation/i);
  });
});
