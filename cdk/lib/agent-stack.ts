import { execFileSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";

import { CfnResource, Duration, Stack } from "aws-cdk-lib";
import * as iam from "aws-cdk-lib/aws-iam";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as logs from "aws-cdk-lib/aws-logs";
import { PythonLayerVersion } from "@aws-cdk/aws-lambda-python-alpha";
import { Construct } from "constructs";

import { StageStack, StageStackProps } from "./stage-stack";

const POWERS = ["AUSTRIA", "ENGLAND", "FRANCE", "GERMANY", "ITALY", "RUSSIA", "TURKEY"];

export interface AgentStackProps extends StageStackProps {
  readonly bundlePythonDependencies?: boolean;
  // Overridable so CDK tests can point at a fixture instead of the real deployment config.
  readonly gameConfigPath?: string;
}

interface HarnessAction {
  readonly description: string;
  readonly inputSchema: Record<string, unknown>;
  readonly name: string;
}

interface DeploymentPowerConfig {
  readonly modelId: string;
  readonly provider: string;
}

interface DeploymentGameConfig {
  readonly powers: Record<string, DeploymentPowerConfig>;
}

interface ModelCatalogEntry {
  readonly modelId: string;
  readonly apiFormat?: string;
  readonly additionalModelRequestFields?: Record<string, unknown>;
}

// Fixed, cheap model for the narrator role; not part of the per-game model comparison.
const NARRATOR_MODEL_ID = "eu.amazon.nova-pro-v1:0";

export class AgentStack extends StageStack {
  public readonly harnessArns: Record<string, string> = {};
  public readonly harnessModelIds: Record<string, string> = {};
  public readonly harnessBridge: lambda.Function;
  public readonly narratorHarnessArn: string;

  public constructor(scope: Construct, id: string, props: AgentStackProps) {
    super(scope, id, props);

    const deploymentConfig = JSON.parse(
      readFileSync(
        props.gameConfigPath ?? `${__dirname}/../../config/default-game-config.json`,
        "utf8",
      ),
    ) as DeploymentGameConfig;
    const modelCatalog = JSON.parse(
      readFileSync(`${__dirname}/../../config/model-catalog.json`, "utf8"),
    ) as ModelCatalogEntry[];
    const modelCatalogById = new Map(modelCatalog.map((entry) => [entry.modelId, entry]));
    // Mirrors agents/harness_bridge.py's per-call model override: non-Anthropic models (e.g.
    // NVIDIA Nemotron) need apiFormat/additionalParams set explicitly, looked up from the same
    // catalog so the baked-in Harness default doesn't drift from what's used at runtime.
    const bedrockModelConfig = (modelId: string): Record<string, unknown> => {
      const catalogEntry = modelCatalogById.get(modelId);
      const config: Record<string, unknown> = { ModelId: modelId };
      if (catalogEntry?.apiFormat) {
        config.ApiFormat = catalogEntry.apiFormat;
      }
      if (
        catalogEntry?.additionalModelRequestFields &&
        Object.keys(catalogEntry.additionalModelRequestFields).length > 0
      ) {
        config.AdditionalParams = {
          additionalModelRequestFields: catalogEntry.additionalModelRequestFields,
        };
      }
      return config;
    };
    const rulesLayer = readFileSync(
      `${__dirname}/../../agents/prompts/rules_layer.md`,
      "utf8",
    ).trim();
    const personaTemplate = readFileSync(
      `${__dirname}/../../agents/prompts/persona_template.md`,
      "utf8",
    ).trim();
    // Single source of truth for adjacency is the vendored pydip map; render it here so the
    // Harness's baked-in system prompt never drifts from engine/map_render.py's own tests.
    // Falls back to the PATH python3 (e.g. in CI, which installs deps into the system interpreter
    // rather than a project-local .venv) when no .venv exists.
    const venvPython = `${__dirname}/../../.venv/bin/python`;
    const pythonExecutable = existsSync(venvPython) ? venvPython : "python3";
    const mapAdjacency = execFileSync(
      pythonExecutable,
      ["-c", "from engine.map_render import render_static_map; print(render_static_map())"],
      { cwd: `${__dirname}/../..`, encoding: "utf8" },
    ).trim();
    const actions = JSON.parse(
      readFileSync(`${__dirname}/../../agents/schema/actions.json`, "utf8"),
    ) as HarnessAction[];
    const stageLabel = props.stageName === "dev" ? "Dev" : "Demo";
    // Context override for testing a model without editing default-game-config.json, e.g.:
    //   cdk deploy dev/Agent -c agentModelId=eu.google.gemma-4-26b-a4b-v1:0
    //   cdk deploy dev/Agent -c agentModelId:FRANCE=eu.google.gemma-4-26b-a4b-v1:0
    // Per-power keys take precedence over the blanket "agentModelId" key.
    const resolveModelId = (power: string, configuredModelId: string): string =>
      (this.node.tryGetContext(`agentModelId:${power}`) as string | undefined) ??
      (this.node.tryGetContext("agentModelId") as string | undefined) ??
      configuredModelId;
    const bedrockModelResources = (modelId: string): string[] => {
      const foundationModelArn = (id: string, region: string): string =>
        `arn:${Stack.of(this).partition}:bedrock:${region}::foundation-model/${id}`;
      // Cross-region inference profile prefixes; each can route to any region within its
      // geography (not just the stack's own region), so the underlying foundation-model
      // grant must be wildcarded for all of them, not just "global.".
      const crossRegionPrefixes = ["global.", "us.", "eu.", "apac."];
      const prefix = crossRegionPrefixes.find((candidate) => modelId.startsWith(candidate));
      if (!prefix) {
        return [foundationModelArn(modelId, Stack.of(this).region)];
      }
      return [
        `arn:${Stack.of(this).partition}:bedrock:${Stack.of(this).region}:${Stack.of(this).account}:inference-profile/${modelId}`,
        foundationModelArn(modelId.slice(prefix.length), "*"),
      ];
    };
    // Models served over a non-Converse ApiFormat (e.g. NVIDIA Nemotron's chat_completions) are
    // proxied through Bedrock's "Mantle" backend, which needs its own IAM grants distinct from
    // bedrock:InvokeModel. CallWithBearerToken is only ever granted on "*" (Mantle rejects a
    // scoped resource for it).
    const grantMantleAccessIfNeeded = (role: iam.Role, modelId: string): void => {
      if (!modelCatalogById.get(modelId)?.apiFormat) {
        return;
      }
      role.addToPolicy(
        new iam.PolicyStatement({
          actions: ["bedrock-mantle:CreateInference"],
          resources: [
            `arn:${Stack.of(this).partition}:bedrock-mantle:${Stack.of(this).region}:${Stack.of(this).account}:project/default`,
          ],
        }),
      );
      role.addToPolicy(
        new iam.PolicyStatement({
          actions: ["bedrock-mantle:CallWithBearerToken"],
          resources: ["*"],
        }),
      );
    };
    const memory = new CfnResource(this, "AgentMemory", {
      type: "AWS::BedrockAgentCore::Memory",
      properties: {
        Name: `Diplomacy${stageLabel}Memory`,
        Description: "Private per-power Diplomacy agent memory.",
        EventExpiryDuration: 30,
      },
    });
    const harnessResources: CfnResource[] = [];
    for (const power of POWERS) {
      const powerConfig = deploymentConfig.powers[power];
      const modelId = resolveModelId(power, powerConfig.modelId);
      const harnessRole = new iam.Role(this, `${power}HarnessRole`, {
        assumedBy: new iam.ServicePrincipal("bedrock-agentcore.amazonaws.com"),
      });
      harnessRole.addToPolicy(
        new iam.PolicyStatement({
          actions: ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
          resources: bedrockModelResources(modelId),
        }),
      );
      grantMantleAccessIfNeeded(harnessRole, modelId);
      harnessRole.addToPolicy(
        new iam.PolicyStatement({
          actions: [
            "bedrock-agentcore:ListEvents",
            "bedrock-agentcore:GetEvent",
            "bedrock-agentcore:CreateEvent",
          ],
          resources: [memory.getAtt("MemoryArn").toString()],
        }),
      );
      harnessRole.addToPolicy(
        new iam.PolicyStatement({
          actions: [
            "logs:PutResourcePolicy",
            "logs:CreateLogGroup",
            "logs:CreateLogStream",
            "logs:DescribeLogGroups",
            "logs:DescribeLogStreams",
            "logs:PutLogEvents",
          ],
          resources: ["*"],
        }),
      );
      harnessRole.addToPolicy(
        new iam.PolicyStatement({
          actions: [
            "xray:PutTraceSegments",
            "xray:PutTelemetryRecords",
            "xray:GetSamplingRules",
            "xray:GetSamplingTargets",
          ],
          resources: ["*"],
        }),
      );
      harnessRole.addToPolicy(
        new iam.PolicyStatement({
          actions: ["cloudwatch:PutMetricData"],
          resources: ["*"],
          conditions: {
            StringEquals: {
              "cloudwatch:namespace": "bedrock-agentcore",
            },
          },
        }),
      );
      const harness = new CfnResource(this, `${power}Harness`, {
        type: "AWS::BedrockAgentCore::Harness",
        properties: {
          HarnessName: `Diplomacy${stageLabel}${power}`,
          ExecutionRoleArn: harnessRole.roleArn,
          Model: {
            BedrockModelConfig: bedrockModelConfig(modelId),
          },
          SystemPrompt: [
            {
              Text: `${rulesLayer}\n\n${personaTemplate.replace("{power}", power)}\n\nMap adjacency:\n${mapAdjacency}`,
            },
          ],
          Memory: {
            AgentCoreMemoryConfiguration: {
              Arn: memory.getAtt("MemoryArn"),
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
          Tools: actions.map((action) => ({
            Type: "inline_function",
            Name: action.name,
            Config: {
              InlineFunction: {
                Description: action.description,
                InputSchema: action.inputSchema,
              },
            },
          })),
          AllowedTools: ["*"],
        },
      });
      harness.addResourceDependency(memory);
      this.harnessArns[power] = harness.getAtt("Arn").toString();
      this.harnessModelIds[power] = modelId;
      harnessResources.push(harness);
    }

    const narratorPrompt = readFileSync(
      `${__dirname}/../../agents/prompts/narrator_prompt.md`,
      "utf8",
    ).trim();
    const narratorActions = JSON.parse(
      readFileSync(`${__dirname}/../../agents/schema/narrator_actions.json`, "utf8"),
    ) as HarnessAction[];
    const narratorRole = new iam.Role(this, "NarratorHarnessRole", {
      assumedBy: new iam.ServicePrincipal("bedrock-agentcore.amazonaws.com"),
    });
    narratorRole.addToPolicy(
      new iam.PolicyStatement({
        actions: ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
        resources: bedrockModelResources(NARRATOR_MODEL_ID),
      }),
    );
    grantMantleAccessIfNeeded(narratorRole, NARRATOR_MODEL_ID);
    narratorRole.addToPolicy(
      new iam.PolicyStatement({
        actions: [
          "bedrock-agentcore:ListEvents",
          "bedrock-agentcore:GetEvent",
          "bedrock-agentcore:CreateEvent",
        ],
        resources: [memory.getAtt("MemoryArn").toString()],
      }),
    );
    narratorRole.addToPolicy(
      new iam.PolicyStatement({
        actions: [
          "logs:PutResourcePolicy",
          "logs:CreateLogGroup",
          "logs:CreateLogStream",
          "logs:DescribeLogGroups",
          "logs:DescribeLogStreams",
          "logs:PutLogEvents",
        ],
        resources: ["*"],
      }),
    );
    narratorRole.addToPolicy(
      new iam.PolicyStatement({
        actions: [
          "xray:PutTraceSegments",
          "xray:PutTelemetryRecords",
          "xray:GetSamplingRules",
          "xray:GetSamplingTargets",
        ],
        resources: ["*"],
      }),
    );
    narratorRole.addToPolicy(
      new iam.PolicyStatement({
        actions: ["cloudwatch:PutMetricData"],
        resources: ["*"],
        conditions: {
          StringEquals: {
            "cloudwatch:namespace": "bedrock-agentcore",
          },
        },
      }),
    );
    const narratorHarness = new CfnResource(this, "NarratorHarness", {
      type: "AWS::BedrockAgentCore::Harness",
      properties: {
        HarnessName: `Diplomacy${stageLabel}NARRATOR`,
        ExecutionRoleArn: narratorRole.roleArn,
        Model: {
          BedrockModelConfig: bedrockModelConfig(NARRATOR_MODEL_ID),
        },
        SystemPrompt: [{ Text: narratorPrompt }],
        Memory: {
          AgentCoreMemoryConfiguration: {
            Arn: memory.getAtt("MemoryArn"),
            MessagesCount: 20,
          },
        },
        Truncation: {
          Strategy: "summarization",
          Config: {
            Summarization: {
              PreserveRecentMessages: 20,
            },
          },
        },
        Tools: narratorActions.map((action) => ({
          Type: "inline_function",
          Name: action.name,
          Config: {
            InlineFunction: {
              Description: action.description,
              InputSchema: action.inputSchema,
            },
          },
        })),
        AllowedTools: ["*"],
      },
    });
    narratorHarness.addResourceDependency(memory);
    this.narratorHarnessArn = narratorHarness.getAtt("Arn").toString();
    harnessResources.push(narratorHarness);

    this.harnessBridge = new lambda.Function(this, "HarnessBridge", {
      runtime: lambda.Runtime.PYTHON_3_14,
      handler: "agents.harness_bridge.lambda_handler",
      code: lambda.Code.fromAsset(`${__dirname}/../..`, {
        exclude: [".git/**", ".venv/**", "cdk/**", "engine/**", "web/**"],
      }),
      // The Lambda runtime's preinstalled boto3/botocore predates InvokeHarness's
      // additionalParams/apiFormat fields (used to enable model thinking); pin a layer with a
      // known-good version instead of relying on the runtime default.
      layers: [
        (props.bundlePythonDependencies ?? true)
          ? new PythonLayerVersion(this, "HarnessBridgeDependencies", {
              entry: join(__dirname, "../../agents/layer"),
              compatibleRuntimes: [lambda.Runtime.PYTHON_3_14],
            })
          : new lambda.LayerVersion(this, "HarnessBridgeDependencies", {
              code: lambda.Code.fromAsset(join(__dirname, "../../agents/layer")),
              compatibleRuntimes: [lambda.Runtime.PYTHON_3_14],
            }),
      ],
      // Matches NegotiationTurn's (orchestration-stack.ts) timeout - must exceed the largest
      // configurable modelCallTimeoutSeconds, or Lambda kills the invocation before that HTTP
      // read-timeout ever gets a chance to fire.
      timeout: Duration.seconds(240),
      // Explicit LogGroup (not the Lambda service's implicit one) so it inherits the stack's
      // "Application" tag and the developer IAM policy's tag-conditioned logs:* grant applies.
      logGroup: new logs.LogGroup(this, "HarnessBridgeLogs", {
        retention: logs.RetentionDays.ONE_WEEK,
      }),
    });
    this.harnessBridge.addToRolePolicy(
      new iam.PolicyStatement({
        actions: ["bedrock-agentcore:InvokeHarness", "bedrock-agentcore:InvokeAgentRuntime"],
        resources: [...Object.values(this.harnessArns), this.narratorHarnessArn],
      }),
    );
    for (const harness of harnessResources) {
      this.harnessBridge.node.addDependency(harness);
    }
  }
}
