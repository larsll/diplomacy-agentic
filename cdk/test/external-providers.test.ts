import { join } from "node:path";

import { App } from "aws-cdk-lib";
import { Match, Template } from "aws-cdk-lib/assertions";

import { AiDiplomacyStage } from "../lib/application-stage";
import {
  ExternalProviderBinding,
  parseExternalProvidersContext,
  validateExternalProviders,
} from "../lib/external-providers";

const TEST_GAME_CONFIG_PATH = join(__dirname, "fixtures/test-game-config.json");
const EXTERNAL_CATALOG_PATH = join(__dirname, "fixtures/external-model-catalog.json");
const SENTINEL = "sk-test-SENTINEL";
const OLLAMA_SECRET_ARN =
  "arn:aws:secretsmanager:eu-central-1:111111111111:secret:diplomacy/ollama-cloud-AbCdEf";
const HF_SECRET_ARN =
  "arn:aws:secretsmanager:eu-central-1:111111111111:secret:diplomacy/huggingface-GhIjKl";
const OLLAMA_KMS_ARN =
  "arn:aws:kms:eu-central-1:111111111111:key/1234abcd-12ab-34cd-56ef-1234567890ab";
const ENABLED: Record<string, ExternalProviderBinding> = {
  "ollama-cloud": { secretArn: OLLAMA_SECRET_ARN, kmsKeyArn: OLLAMA_KMS_ARN },
  huggingface: { secretArn: HF_SECRET_ARN },
};
const AGENT = 2;
const ORCHESTRATION = 3;
const API = 4;

interface Statement {
  Effect?: string;
  Action: string | string[];
  Resource: unknown;
  Condition?: unknown;
}

interface Resource {
  Type?: string;
  Properties?: {
    EnvironmentVariables?: Record<string, string>;
    PolicyDocument?: { Statement: Statement[] };
    Policies?: { PolicyDocument: { Statement: Statement[] } }[];
  };
}

function buildStage(
  options: {
    externalProviders?: Record<string, ExternalProviderBinding>;
    context?: Record<string, string>;
    modelCatalogPath?: string;
  } = {},
): AiDiplomacyStage {
  return new AiDiplomacyStage(new App({ context: options.context }), "dev", {
    env: { account: "111111111111", region: "eu-central-1" },
    namespace: "dev",
    bundlePythonDependencies: false,
    gameConfigPath: TEST_GAME_CONFIG_PATH,
    modelCatalogPath: options.modelCatalogPath ?? EXTERNAL_CATALOG_PATH,
    externalProviders: options.externalProviders,
  });
}

const resourcesOf = (template: Template, type: string): Resource[] =>
  Object.values(template.toJSON().Resources as Record<string, Resource>).filter(
    (resource) => resource.Type === type,
  );

function statementsOf(template: Template): Statement[] {
  return [
    ...resourcesOf(template, "AWS::IAM::Policy").flatMap(
      (policy) => policy.Properties?.PolicyDocument?.Statement ?? [],
    ),
    ...resourcesOf(template, "AWS::IAM::Role").flatMap((role) =>
      (role.Properties?.Policies ?? []).flatMap((policy) => policy.PolicyDocument.Statement),
    ),
  ];
}

const actionsOf = (statement: Statement): string[] => ([] as string[]).concat(statement.Action);

const statementsWithAction = (template: Template, pattern: RegExp): Statement[] =>
  statementsOf(template).filter((statement) => actionsOf(statement).some((a) => pattern.test(a)));

const runtimeEnvironments = (stage: AiDiplomacyStage): Record<string, string>[] =>
  resourcesOf(
    Template.fromStack(stage.applicationStacks[AGENT]),
    "AWS::BedrockAgentCore::Runtime",
  ).map((runtime) => runtime.Properties?.EnvironmentVariables ?? {});

describe("runtime role access to enabled external providers", () => {
  test("grants exact secret and conditioned KMS permissions for enabled providers only", () => {
    const template = Template.fromStack(
      buildStage({ externalProviders: ENABLED }).applicationStacks[AGENT],
    );

    const secretStatements = statementsWithAction(template, /^secretsmanager:/);
    expect(secretStatements.map((statement) => statement.Resource).sort()).toEqual(
      [HF_SECRET_ARN, OLLAMA_SECRET_ARN].sort(),
    );
    for (const statement of secretStatements) {
      expect(statement.Effect).toBe("Allow");
      expect(actionsOf(statement)).toEqual(["secretsmanager:GetSecretValue"]);
      expect(statement.Condition).toBeUndefined();
    }

    const kmsStatements = statementsWithAction(template, /^kms:/);
    expect(kmsStatements).toEqual([
      {
        Effect: "Allow",
        Action: "kms:Decrypt",
        Resource: OLLAMA_KMS_ARN,
        Condition: {
          StringEquals: {
            "kms:ViaService": "secretsmanager.eu-central-1.amazonaws.com",
            "kms:EncryptionContext:SecretARN": OLLAMA_SECRET_ARN,
          },
        },
      },
    ]);
    expect(statementsWithAction(template, /^secretsmanager:(?!GetSecretValue$)/)).toEqual([]);
  });

  test("adds no secrets or KMS statement when no provider is enabled", () => {
    const template = Template.fromStack(buildStage().applicationStacks[AGENT]);

    expect(statementsWithAction(template, /^(secretsmanager|kms):/)).toEqual([]);
  });

  test("no other role is granted secrets or KMS decrypt access", () => {
    const stage = buildStage({ externalProviders: ENABLED });

    stage.applicationStacks.forEach((stack, index) => {
      if (index === AGENT) return;
      expect(statementsWithAction(Template.fromStack(stack), /^(secretsmanager|kms):/)).toEqual([]);
    });
  });
});

describe("secrets are referenced, never embedded", () => {
  test("an apiKey property is rejected and its value is never echoed", () => {
    const bindingWithKey = { secretArn: OLLAMA_SECRET_ARN, apiKey: SENTINEL };

    expect(() => buildStage({ externalProviders: { "ollama-cloud": bindingWithKey } })).toThrow(
      /unsupported properties \("apiKey"\)/,
    );
    try {
      validateExternalProviders({ "ollama-cloud": bindingWithKey });
    } catch (error) {
      expect((error as Error).message).not.toContain(SENTINEL);
    }
  });

  test("no synthesized template contains a sentinel secret value", () => {
    const stage = buildStage({
      externalProviders: ENABLED,
      context: { apiKey: SENTINEL, OLLAMA_API_KEY: SENTINEL },
    });
    const serialized = stage.applicationStacks.map((stack) =>
      JSON.stringify(Template.fromStack(stack).toJSON()),
    );

    for (const template of serialized) {
      expect(template).not.toContain(SENTINEL);
    }
    expect(serialized.join("")).toContain(OLLAMA_SECRET_ARN);
  });

  test("runtime environments carry ARN references and provider names only", () => {
    const environments = runtimeEnvironments(buildStage({ externalProviders: ENABLED }));

    expect(environments).toHaveLength(8);
    for (const environment of environments) {
      expect(JSON.parse(environment.DIPLOMACY_PROVIDER_SECRET_ARNS)).toEqual({
        huggingface: HF_SECRET_ARN,
        "ollama-cloud": OLLAMA_SECRET_ARN,
      });
      expect(environment.DIPLOMACY_ENABLED_EXTERNAL_PROVIDERS).toBe("huggingface,ollama-cloud");
      expect(Object.values(environment).join(" ")).not.toContain(OLLAMA_KMS_ARN);
    }
  });

  test("runtime environments are empty-but-present when no provider is enabled", () => {
    for (const environment of runtimeEnvironments(buildStage())) {
      expect(environment.DIPLOMACY_PROVIDER_SECRET_ARNS).toBe("{}");
      expect(environment.DIPLOMACY_ENABLED_EXTERNAL_PROVIDERS).toBe("");
    }
  });
});

describe("model identity is the {provider, modelId} pair", () => {
  test("runtime environments carry DIPLOMACY_MODEL_PROVIDER, the narrator from the catalog", () => {
    const environments = runtimeEnvironments(buildStage());
    const narrator = environments.find((environment) => environment.DIPLOMACY_ROLE === "NARRATOR");

    expect(narrator).toMatchObject({
      DIPLOMACY_MODEL_ID: "global.anthropic.claude-haiku-5-5",
      DIPLOMACY_MODEL_PROVIDER: "bedrock-runtime",
    });
    for (const environment of environments) {
      expect(environment.DIPLOMACY_MODEL_PROVIDER).toMatch(/^bedrock-(runtime|mantle)$/);
    }
  });

  test("a provider override disambiguates a modelId offered by several providers", () => {
    const stage = buildStage({
      context: {
        "agentModelId:AUSTRIA": "org/model:together",
        "agentModelProvider:AUSTRIA": "huggingface",
      },
    });
    const austria = runtimeEnvironments(stage).find((env) => env.DIPLOMACY_ROLE === "AUSTRIA");

    expect(austria).toMatchObject({
      DIPLOMACY_MODEL_ID: "org/model:together",
      DIPLOMACY_MODEL_PROVIDER: "huggingface",
    });
  });

  test("a modelId override without a provider uses the single catalog provider", () => {
    const stage = buildStage({ context: { "agentModelId:ENGLAND": "gpt-oss:120b" } });
    const england = runtimeEnvironments(stage).find((env) => env.DIPLOMACY_ROLE === "ENGLAND");

    expect(england).toMatchObject({
      DIPLOMACY_MODEL_ID: "gpt-oss:120b",
      DIPLOMACY_MODEL_PROVIDER: "ollama-cloud",
    });
  });

  test("an ambiguous or missing modelId override is rejected", () => {
    expect(() => buildStage({ context: { agentModelId: "org/model:together" } })).toThrow(
      /offered by several providers.*specify the provider/,
    );
    expect(() => buildStage({ context: { agentModelId: "no/such-model" } })).toThrow(
      /not in the model catalog/,
    );
    expect(() =>
      buildStage({
        context: {
          "agentModelId:AUSTRIA": "gpt-oss:120b",
          "agentModelProvider:AUSTRIA": "huggingface",
        },
      }),
    ).toThrow(/not in the model catalog/);
  });

  test("Bedrock IAM never contains resources for external model ids", () => {
    const template = Template.fromStack(buildStage().applicationStacks[AGENT]);
    const invoke = statementsWithAction(template, /^bedrock:InvokeModel/);
    const serialized = JSON.stringify(invoke);

    expect(invoke.length).toBeGreaterThan(0);
    expect(serialized).toContain("foundation-model/openai.gpt-oss-120b");
    expect(serialized).not.toContain("org/model");
    expect(serialized).not.toContain("together");
    expect(serialized).not.toContain("gpt-oss:120b");
  });

  test("keeps the bedrock-runtime and bedrock-mantle conditional grants", () => {
    const template = Template.fromStack(buildStage().applicationStacks[AGENT]);

    expect(statementsWithAction(template, /^bedrock-mantle:CreateInference$/)).toHaveLength(1);
    expect(statementsWithAction(template, /^bedrock-mantle:CallWithBearerToken$/)).toHaveLength(1);
    // The fixture's only bedrock-runtime entries use converse_stream, so no OpenAI-format grant.
    expect(statementsWithAction(template, /^bedrock:CallWithBearerToken$/)).toEqual([]);
  });
});

describe("Step Functions carry provider next to every modelId", () => {
  test("every `modelId.$` has a sibling `provider.$` from the same source path", () => {
    const template = Template.fromStack(buildStage().applicationStacks[ORCHESTRATION]);
    const definition = (
      Object.values(
        template.toJSON().Resources as Record<
          string,
          Resource & {
            Properties?: { DefinitionString?: { "Fn::Join": [string, unknown[]] } };
          }
        >,
      ).find((resource) => resource.Type === "AWS::StepFunctions::StateMachine")?.Properties as {
        DefinitionString: { "Fn::Join": [string, unknown[]] };
      }
    ).DefinitionString["Fn::Join"][1]
      .map((fragment) => (typeof fragment === "string" ? fragment : "RESOURCE"))
      .join("");
    const sites: Record<string, unknown>[] = [];
    const walk = (node: unknown): void => {
      if (Array.isArray(node)) node.forEach(walk);
      else if (node && typeof node === "object") {
        const record = node as Record<string, unknown>;
        if ("modelId.$" in record) sites.push(record);
        Object.values(record).forEach(walk);
      }
    };
    walk(JSON.parse(definition));

    // ComputeRuntimeModels' seven per-power entries + 6 Map selectors + 6 payloads + 7 failures.
    expect(sites.length).toBeGreaterThanOrEqual(20);
    for (const site of sites) {
      expect(site["provider.$"]).toBe(
        (site["modelId.$"] as string).replace(/modelId$/, "provider"),
      );
    }
    expect(definition).toContain('"provider.$":"$.config.powers.AUSTRIA.provider"');
  });
});

describe("API lambdas get provider names only", () => {
  test.each(["api.get_config.lambda_handler", "api.create_game.lambda_handler"])(
    "%s lists enabled providers sorted, without ARNs",
    (handler) => {
      const template = Template.fromStack(
        buildStage({ externalProviders: ENABLED }).applicationStacks[API],
      );

      template.hasResourceProperties("AWS::Lambda::Function", {
        Handler: handler,
        Environment: {
          Variables: Match.objectLike({ ENABLED_EXTERNAL_PROVIDERS: "huggingface,ollama-cloud" }),
        },
      });
      expect(JSON.stringify(template.toJSON())).not.toContain("secretsmanager");
    },
  );

  test("the value is an empty string when no provider is enabled", () => {
    Template.fromStack(buildStage().applicationStacks[API]).hasResourceProperties(
      "AWS::Lambda::Function",
      {
        Handler: "api.get_config.lambda_handler",
        Environment: { Variables: Match.objectLike({ ENABLED_EXTERNAL_PROVIDERS: "" }) },
      },
    );
  });
});

describe("external provider validation", () => {
  const valid = { "ollama-cloud": { secretArn: OLLAMA_SECRET_ARN } };

  test("accepts external providers with optional kmsKeyArn", () => {
    expect(validateExternalProviders(ENABLED)).toEqual(ENABLED);
    expect(validateExternalProviders(valid)).toEqual(valid);
    expect(validateExternalProviders(undefined)).toEqual({});
  });

  test.each(["openai", "bedrock-runtime", "bedrock-mantle", "__proto__", "constructor", ""])(
    "rejects provider name %j",
    (name) => {
      expect(() =>
        validateExternalProviders(
          JSON.parse(`{${JSON.stringify(name)}: {"secretArn": "${OLLAMA_SECRET_ARN}"}}`),
        ),
      ).toThrow(/is not an external provider/);
    },
  );

  test.each([
    "not-an-arn",
    "arn:aws:secretsmanager:eu-central-1:111111111111:secret:name*",
    "arn:aws:secretsmanager:eu-central-1:1111:secret:name-AbCdEf",
    "arn:aws:ssm:eu-central-1:111111111111:parameter/name",
    "arn:aws:s3:::bucket",
    SENTINEL,
  ])("rejects secretArn %j", (secretArn) => {
    expect(() => validateExternalProviders({ huggingface: { secretArn } })).toThrow(
      /secretArn must be a complete Secrets Manager secret ARN/,
    );
  });

  test("an empty binding means a created secret; kmsKeyArn requires secretArn", () => {
    expect(validateExternalProviders({ huggingface: {} })).toEqual({ huggingface: {} });
    expect(() => validateExternalProviders({ huggingface: { kmsKeyArn: OLLAMA_KMS_ARN } })).toThrow(
      /kmsKeyArn requires secretArn/,
    );
    expect(() => validateExternalProviders({ huggingface: "arn" })).toThrow(/must be an object/);
  });

  test.each([
    "alias/my-key",
    "arn:aws:kms:eu-central-1:111111111111:alias/my-key",
    "arn:aws:kms:eu-central-1:111111111111:key/*",
    "arn:aws:kms:eu-central-1:111111111111:key/",
  ])("rejects kmsKeyArn %j", (kmsKeyArn) => {
    expect(() =>
      validateExternalProviders({ huggingface: { secretArn: HF_SECRET_ARN, kmsKeyArn } }),
    ).toThrow(/kmsKeyArn must be a KMS key ARN/);
  });

  test.each(["apiKey", "value", "headers", "baseUrl", "token"])(
    "rejects extra property %s without echoing its value",
    (property) => {
      const binding = { secretArn: HF_SECRET_ARN, [property]: SENTINEL };

      expect(() => validateExternalProviders({ huggingface: binding })).toThrow(
        new RegExp(`unsupported properties \\("${property}"\\)`),
      );
      expect(() => validateExternalProviders({ huggingface: binding })).not.toThrow(SENTINEL);
    },
  );

  test("parses the context value as an object, a JSON string, or provider names", () => {
    expect(parseExternalProvidersContext(valid)).toEqual(valid);
    expect(parseExternalProvidersContext(JSON.stringify(valid))).toEqual(valid);
    expect(parseExternalProvidersContext(undefined)).toBeUndefined();
    expect(parseExternalProvidersContext("")).toBeUndefined();
    expect(parseExternalProvidersContext(" ")).toBeUndefined();
    expect(parseExternalProvidersContext("ollama-cloud")).toEqual({ "ollama-cloud": {} });
    expect(parseExternalProvidersContext(" ollama-cloud , huggingface ")).toEqual({
      "ollama-cloud": {},
      huggingface: {},
    });
    expect(() => parseExternalProvidersContext("openai")).toThrow(/is not an external provider/);
    expect(() => parseExternalProvidersContext(`{"x": "${SENTINEL}"`)).toThrow(/not valid JSON$/);
    expect(() => parseExternalProvidersContext(["ollama-cloud"])).toThrow(/must be an object/);
  });
});

describe("a provider without secretArn gets a created secret", () => {
  const template = (): Template =>
    Template.fromStack(
      buildStage({
        externalProviders: { "ollama-cloud": {}, huggingface: { secretArn: HF_SECRET_ARN } },
      }).applicationStacks[AGENT],
    );

  test("creates one named secret holding an empty apiKey, deleted with the sandbox stack", () => {
    const created = template();

    created.resourceCountIs("AWS::SecretsManager::Secret", 1);
    created.hasResource("AWS::SecretsManager::Secret", {
      Properties: {
        Name: "ai-diplomacy/dev/ollama-cloud",
        SecretString: JSON.stringify({ apiKey: "" }),
      },
      DeletionPolicy: "Delete",
    });
  });

  test("grants the runtime read access to the created and the imported secret only", () => {
    const created = template();
    const [secretId] = Object.keys(created.findResources("AWS::SecretsManager::Secret"));

    const resources = statementsWithAction(created, /^secretsmanager:/).map((s) => s.Resource);
    expect(resources).toHaveLength(2);
    expect(resources).toContainEqual({ Ref: secretId });
    expect(resources).toContainEqual(HF_SECRET_ARN);
    expect(statementsWithAction(created, /^kms:/)).toEqual([]);
  });

  test("passes the created secret's ARN to every runtime", () => {
    const created = template();
    const [secretId] = Object.keys(created.findResources("AWS::SecretsManager::Secret"));

    created.allResourcesProperties("AWS::BedrockAgentCore::Runtime", {
      EnvironmentVariables: Match.objectLike({
        DIPLOMACY_ENABLED_EXTERNAL_PROVIDERS: "huggingface,ollama-cloud",
        DIPLOMACY_PROVIDER_SECRET_ARNS: {
          "Fn::Join": [
            "",
            [`{"huggingface":"${HF_SECRET_ARN}","ollama-cloud":"`, { Ref: secretId }, '"}'],
          ],
        },
      }),
    });
  });

  test("retained deployments keep the created secret", () => {
    const stage = new AiDiplomacyStage(new App(), "prd", {
      env: { account: "111111111111", region: "eu-central-1" },
      namespace: "prd",
      retain: true,
      bundlePythonDependencies: false,
      gameConfigPath: TEST_GAME_CONFIG_PATH,
      modelCatalogPath: EXTERNAL_CATALOG_PATH,
      externalProviders: { "ollama-cloud": {} },
    });

    Template.fromStack(stage.applicationStacks[AGENT]).hasResource("AWS::SecretsManager::Secret", {
      Properties: { Name: "ai-diplomacy/prd/ollama-cloud" },
      DeletionPolicy: "Retain",
    });
  });
});
