import { readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { tmpdir } from "node:os";
import { App } from "aws-cdk-lib";
import { Template } from "aws-cdk-lib/assertions";

import { AiDiplomacyStage } from "../lib/application-stage";
import { loadProviderRegistry } from "../lib/external-providers";

const TEST_GAME_CONFIG_PATH = join(__dirname, "fixtures/test-game-config.json");
const MODEL_CATALOG_PATH = join(__dirname, "..", "..", "lib", "config", "model-catalog.json");

interface CatalogEntry {
  modelId: string;
  provider: string;
}

interface PolicyStatement {
  Action: string | string[];
  Resource: unknown;
}

interface TemplateResource {
  Type?: string;
  Properties?: {
    EnvironmentVariables?: Record<string, unknown>;
    RoleArn?: unknown;
    PolicyDocument?: { Statement: PolicyStatement[] };
  };
}

function resourcesOfType(template: Template, type: string): TemplateResource[] {
  return Object.values(template.toJSON().Resources as Record<string, TemplateResource>).filter(
    (resource) => resource.Type === type,
  );
}

function buildStage(modelCatalogPath: string = MODEL_CATALOG_PATH) {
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

function statementFor(template: Template, action: string): PolicyStatement | undefined {
  const [policy] = resourcesOfType(template, "AWS::IAM::Policy");
  return policy.Properties?.PolicyDocument?.Statement.find((statement) =>
    ([] as string[]).concat(statement.Action).includes(action),
  );
}

describe("agent stack catalog-wide model access", () => {
  test("every Runtime shares one role and reads model settings from the bundled catalog", () => {
    const template = buildStage();
    const runtimes = resourcesOfType(template, "AWS::BedrockAgentCore::Runtime");

    template.resourceCountIs("AWS::IAM::Role", 1);
    expect(runtimes.length).toBe(8);
    const roleArns = new Set(
      runtimes.map((runtime) => JSON.stringify(runtime.Properties?.RoleArn)),
    );
    expect(roleArns.size).toBe(1);
    for (const runtime of runtimes) {
      expect(Object.keys(runtime.Properties?.EnvironmentVariables ?? {}).sort()).toEqual([
        "DIPLOMACY_ENABLED_EXTERNAL_PROVIDERS",
        "DIPLOMACY_MEMORY_ID",
        "DIPLOMACY_MODEL_ID",
        "DIPLOMACY_MODEL_PROVIDER",
        "DIPLOMACY_PROVIDER_SECRET_ARNS",
        "DIPLOMACY_ROLE",
        "DIPLOMACY_TOOL_NAMES",
      ]);
    }
  });

  test("grants invoke access to every Bedrock catalog model", () => {
    const registry = loadProviderRegistry();
    const catalog = (JSON.parse(readFileSync(MODEL_CATALOG_PATH, "utf8")) as CatalogEntry[]).filter(
      (entry) => registry[entry.provider].external !== true,
    );
    const resources = JSON.stringify(
      statementFor(buildStage(), "bedrock:InvokeModelWithResponseStream"),
    );

    for (const entry of catalog) {
      const unprefixed = entry.modelId.replace(/^(global|us|eu|apac)\./, "");
      expect(resources).toContain(`foundation-model/${unprefixed}`);
      if (unprefixed !== entry.modelId) {
        expect(resources).toContain(`inference-profile/${entry.modelId}`);
      }
    }
  });

  test("grants bearer-token access for both bedrock-runtime OpenAI and Mantle endpoints", () => {
    const template = buildStage();

    expect(statementFor(template, "bedrock:CallWithBearerToken")?.Resource).toBe("*");
    expect(statementFor(template, "bedrock-mantle:CallWithBearerToken")?.Resource).toBe("*");
    expect(JSON.stringify(statementFor(template, "bedrock-mantle:CreateInference"))).toContain(
      "bedrock-mantle:eu-central-1",
    );
  });

  test("omits endpoint grants the catalog does not need", () => {
    const catalog = JSON.parse(readFileSync(MODEL_CATALOG_PATH, "utf8")) as CatalogEntry[];
    const converseOnly = catalog.filter(
      (entry) =>
        entry.provider === "bedrock-runtime" &&
        ((entry as { apiFormat?: string }).apiFormat ?? "converse_stream") === "converse_stream",
    );
    const mantleDefaults = catalog.filter((entry) => entry.modelId === "openai.gpt-oss-120b");
    const tempCatalogPath = join(tmpdir(), `test-catalog-converse-${Date.now()}.json`);
    writeFileSync(tempCatalogPath, JSON.stringify([...converseOnly, ...mantleDefaults]));
    try {
      const template = buildStage(tempCatalogPath);

      expect(statementFor(template, "bedrock:CallWithBearerToken")).toBeUndefined();
      expect(statementFor(template, "bedrock-mantle:CallWithBearerToken")).toBeDefined();
    } finally {
      rmSync(tempCatalogPath, { force: true });
    }
  });

  test("rejects a deployed default model that is not in the catalog", () => {
    const catalog = JSON.parse(readFileSync(MODEL_CATALOG_PATH, "utf8")) as CatalogEntry[];
    const tempCatalogPath = join(tmpdir(), `test-catalog-missing-${Date.now()}.json`);
    writeFileSync(
      tempCatalogPath,
      JSON.stringify(catalog.filter((entry) => entry.modelId !== "nvidia.nemotron-super-3-120b")),
    );
    try {
      expect(() => buildStage(tempCatalogPath)).toThrow(/not in the model catalog/);
    } finally {
      rmSync(tempCatalogPath, { force: true });
    }
  });
});
