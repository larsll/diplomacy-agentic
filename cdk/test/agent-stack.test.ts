import { readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { tmpdir } from "node:os";
import { App } from "aws-cdk-lib";
import { Template } from "aws-cdk-lib/assertions";

import { AiDiplomacyStage } from "../lib/application-stage";

const TEST_GAME_CONFIG_PATH = join(__dirname, "fixtures/test-game-config.json");
const MODEL_CATALOG_PATH = join(__dirname, "..", "..", "lib", "config", "model-catalog.json");

interface RuntimeResource {
  Type?: string;
  Properties?: {
    EnvironmentVariables?: Record<string, unknown>;
  };
}

function runtimeResources(template: Template): RuntimeResource[] {
  return Object.values(template.toJSON().Resources as Record<string, RuntimeResource>).filter(
    (resource) => resource.Type === "AWS::BedrockAgentCore::Runtime",
  );
}

function buildStage(modelCatalogPath: string) {
  const app = new App();
  const stage = new AiDiplomacyStage(app, "dev", {
    env: { account: "111111111111", region: "eu-central-1" },
    namespace: "dev",
    bundlePythonDependencies: false,
    gameConfigPath: TEST_GAME_CONFIG_PATH,
    modelCatalogPath,
  });
  return Template.fromStack(stage.applicationStacks[2]);
}

describe("agent stack rules-primer injection", () => {
  test("defaults DIPLOMACY_INJECT_RULES to true for every runtime", () => {
    const runtimes = runtimeResources(buildStage(MODEL_CATALOG_PATH));
    expect(runtimes.length).toBeGreaterThanOrEqual(8);
    for (const runtime of runtimes) {
      expect(runtime.Properties?.EnvironmentVariables?.DIPLOMACY_INJECT_RULES).toBe("true");
    }
  });

  test("reflects a per-model injectRules opt-out without affecting other models", () => {
    // Used by exactly one power (ITALY) in the test game config.
    const optOutModel = "nvidia.nemotron-super-3-120b";
    const catalog = JSON.parse(readFileSync(MODEL_CATALOG_PATH, "utf8")) as Record<string, unknown>[];
    const patched = catalog.map((entry) =>
      entry.modelId === optOutModel ? { ...entry, injectRules: false } : entry,
    );
    const tempCatalogPath = join(tmpdir(), `test-catalog-opt-out-${Date.now()}.json`);
    writeFileSync(tempCatalogPath, JSON.stringify(patched, null, 2) + "\n");
    try {
      const runtimes = runtimeResources(buildStage(tempCatalogPath));
      const optOutRuntimes = runtimes.filter(
        (runtime) => runtime.Properties?.EnvironmentVariables?.DIPLOMACY_MODEL_ID === optOutModel,
      );
      expect(optOutRuntimes.length).toBe(1);
      expect(optOutRuntimes[0].Properties?.EnvironmentVariables?.DIPLOMACY_INJECT_RULES).toBe("false");
      for (const runtime of runtimes) {
        if (runtime.Properties?.EnvironmentVariables?.DIPLOMACY_MODEL_ID !== optOutModel) {
          expect(runtime.Properties?.EnvironmentVariables?.DIPLOMACY_INJECT_RULES).toBe("true");
        }
      }
    } finally {
      rmSync(tempCatalogPath, { force: true });
    }
  });
});
