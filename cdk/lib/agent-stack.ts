import { readFileSync } from "node:fs";
import { join } from "node:path";

import { CfnResource, Stack } from "aws-cdk-lib";
import { DockerImageAsset, Platform } from "aws-cdk-lib/aws-ecr-assets";
import * as iam from "aws-cdk-lib/aws-iam";
import { Construct } from "constructs";

import { StageStack, StageStackProps } from "./stage-stack";

const POWERS = ["AUSTRIA", "ENGLAND", "FRANCE", "GERMANY", "ITALY", "RUSSIA", "TURKEY"];
const POWER_TOOLS = "submit_orders,send_messages,end_negotiation,diary_entry";
const NARRATOR_MODEL_ID = "openai.gpt-oss-120b";

export interface AgentStackProps extends StageStackProps {
  readonly bundlePythonDependencies?: boolean;
  readonly gameConfigPath?: string;
  readonly modelCatalogPath?: string;
}

interface DeploymentPowerConfig {
  readonly modelId: string;
}

interface DeploymentGameConfig {
  readonly powers: Record<string, DeploymentPowerConfig>;
}

interface ModelCatalogEntry {
  readonly provider: "bedrock-runtime" | "bedrock-mantle";
  readonly apiFormat?: string;
  readonly modelId: string;
}

export class AgentStack extends StageStack {
  public readonly runtimeArns: Record<string, string> = {};
  public readonly narratorRuntimeArn: string;

  public constructor(scope: Construct, id: string, props: AgentStackProps) {
    super(scope, id, props);

    const deploymentConfig = JSON.parse(
      readFileSync(
        props.gameConfigPath ?? `${__dirname}/../../lib/config/default-game-config.json`,
        "utf8",
      ),
    ) as DeploymentGameConfig;
    const modelCatalog = JSON.parse(
      readFileSync(
        props.modelCatalogPath ?? `${__dirname}/../../lib/config/model-catalog.json`,
        "utf8",
      ),
    ) as ModelCatalogEntry[];
    const modelCatalogById = new Map(modelCatalog.map((entry) => [entry.modelId, entry]));
    const stageLabel = props.namespace
      .split("-")
      .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
      .join("");
    const memory = new CfnResource(this, "AgentMemory", {
      type: "AWS::BedrockAgentCore::Memory",
      properties: {
        Name: `Diplomacy${stageLabel}Memory`,
        Description: "Private per-power Diplomacy agent memory.",
        EventExpiryDuration: 30,
      },
    });
    const runtimeImage = new DockerImageAsset(this, "DiplomacyTurnRuntimeImage", {
      directory: join(__dirname, "../.."),
      file: "runtime/diplomacy_turn_agent/Dockerfile",
      platform: Platform.LINUX_ARM64,
    });
    const resolveModelId = (power: string, configuredModelId: string): string =>
      (this.node.tryGetContext(`agentModelId:${power}`) as string | undefined) ??
      (this.node.tryGetContext("agentModelId") as string | undefined) ??
      configuredModelId;
    const bedrockModelResources = (modelId: string): string[] => {
      const foundationModelArn = (model: string, region: string): string =>
        `arn:${Stack.of(this).partition}:bedrock:${region}::foundation-model/${model}`;
      const prefix = ["global.", "us.", "eu.", "apac."].find((item) => modelId.startsWith(item));
      if (!prefix) {
        return [foundationModelArn(modelId, Stack.of(this).region)];
      }
      return [
        `arn:${Stack.of(this).partition}:bedrock:${Stack.of(this).region}:${Stack.of(this).account}:inference-profile/${modelId}`,
        foundationModelArn(modelId.slice(prefix.length), "*"),
      ];
    };
    const projectArn = (service: string): string =>
      `arn:${Stack.of(this).partition}:${service}:${Stack.of(this).region}:${Stack.of(this).account}:project/default`;
    // Every runtime may serve any catalog model, so the shared role is generated from the catalog.
    const grantCatalogModelAccess = (role: iam.Role): void => {
      role.addToPolicy(
        new iam.PolicyStatement({
          actions: ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
          resources: modelCatalog.flatMap((entry) => bedrockModelResources(entry.modelId)),
        }),
      );
      const servesRuntimeOpenAiModels = modelCatalog.some(
        (entry) =>
          entry.provider === "bedrock-runtime" &&
          (entry.apiFormat ?? "converse_stream") !== "converse_stream",
      );
      if (servesRuntimeOpenAiModels) {
        role.addToPolicy(
          new iam.PolicyStatement({
            actions: ["bedrock:InvokeModel"],
            resources: [projectArn("bedrock")],
          }),
        );
        role.addToPolicy(
          new iam.PolicyStatement({ actions: ["bedrock:CallWithBearerToken"], resources: ["*"] }),
        );
      }
      if (modelCatalog.some((entry) => entry.provider === "bedrock-mantle")) {
        role.addToPolicy(
          new iam.PolicyStatement({
            actions: ["bedrock-mantle:CreateInference"],
            resources: [projectArn("bedrock-mantle")],
          }),
        );
        role.addToPolicy(
          new iam.PolicyStatement({
            actions: ["bedrock-mantle:CallWithBearerToken"],
            resources: ["*"],
          }),
        );
      }
    };
    const runtimeRole = new iam.Role(this, "RuntimeRole", {
      assumedBy: new iam.ServicePrincipal("bedrock-agentcore.amazonaws.com"),
    });
    runtimeImage.repository.grantPull(runtimeRole);
    grantCatalogModelAccess(runtimeRole);
    runtimeRole.addToPolicy(
      new iam.PolicyStatement({
        actions: [
          "bedrock-agentcore:ListEvents",
          "bedrock-agentcore:GetEvent",
          "bedrock-agentcore:CreateEvent",
        ],
        resources: [memory.getAtt("MemoryArn").toString()],
      }),
    );
    runtimeRole.addToPolicy(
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
    runtimeRole.addToPolicy(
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
    const runtimeRolePolicy = runtimeRole.node.findChild("DefaultPolicy").node
      .defaultChild as CfnResource;
    const createRuntime = (
      resourceName: string,
      modelId: string,
      toolNames: string,
    ): CfnResource => {
      if (!modelCatalogById.has(modelId)) {
        throw new Error(
          `Runtime ${resourceName} default model ${modelId} is not in the model catalog`,
        );
      }
      const runtime = new CfnResource(this, `${resourceName}Runtime`, {
        type: "AWS::BedrockAgentCore::Runtime",
        properties: {
          AgentRuntimeName: `Diplomacy${stageLabel}${resourceName}`,
          AgentRuntimeArtifact: {
            ContainerConfiguration: { ContainerUri: runtimeImage.imageUri },
          },
          EnvironmentVariables: {
            DIPLOMACY_MEMORY_ID: memory.ref,
            DIPLOMACY_MODEL_ID: modelId,
            DIPLOMACY_ROLE: resourceName,
            DIPLOMACY_TOOL_NAMES: toolNames,
          },
          NetworkConfiguration: { NetworkMode: "PUBLIC" },
          ProtocolConfiguration: "HTTP",
          RoleArn: runtimeRole.roleArn,
        },
      });
      runtime.addResourceDependency(runtimeRolePolicy);
      runtime.addResourceDependency(memory);
      return runtime;
    };

    for (const power of POWERS) {
      const modelId = resolveModelId(power, deploymentConfig.powers[power].modelId);
      const runtime = createRuntime(power, modelId, POWER_TOOLS);
      this.runtimeArns[power] = runtime.getAtt("AgentRuntimeArn").toString();
    }
    const narratorRuntime = createRuntime("NARRATOR", NARRATOR_MODEL_ID, "narrate");
    this.narratorRuntimeArn = narratorRuntime.getAtt("AgentRuntimeArn").toString();
  }
}
