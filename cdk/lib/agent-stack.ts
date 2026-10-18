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
  readonly maxTokens?: number;
  readonly additionalParams?: Record<string, unknown>;
  readonly apiFormat?: string;
  readonly injectRules?: boolean;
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
    const grantRuntimeModelAccess = (role: iam.Role, modelId: string): void => {
      role.addToPolicy(
        new iam.PolicyStatement({
          actions: ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
          resources: bedrockModelResources(modelId),
        }),
      );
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
    const createRuntimeRole = (resourceName: string, modelId: string): iam.Role => {
      const role = new iam.Role(this, `${resourceName}RuntimeRole`, {
        assumedBy: new iam.ServicePrincipal("bedrock-agentcore.amazonaws.com"),
      });
      runtimeImage.repository.grantPull(role);
      grantRuntimeModelAccess(role, modelId);
      role.addToPolicy(
        new iam.PolicyStatement({
          actions: [
            "bedrock-agentcore:ListEvents",
            "bedrock-agentcore:GetEvent",
            "bedrock-agentcore:CreateEvent",
          ],
          resources: [memory.getAtt("MemoryArn").toString()],
        }),
      );
      role.addToPolicy(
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
      role.addToPolicy(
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
      return role;
    };
    const createRuntime = (
      resourceName: string,
      role: iam.Role,
      modelId: string,
      toolNames: string,
    ): CfnResource => {
      const modelConfig = modelCatalogById.get(modelId);
      const runtime = new CfnResource(this, `${resourceName}Runtime`, {
        type: "AWS::BedrockAgentCore::Runtime",
        properties: {
          AgentRuntimeName: `Diplomacy${stageLabel}${resourceName}`,
          AgentRuntimeArtifact: {
            ContainerConfiguration: { ContainerUri: runtimeImage.imageUri },
          },
          EnvironmentVariables: {
            DIPLOMACY_MEMORY_ID: memory.ref,
            DIPLOMACY_INJECT_RULES: String(modelConfig?.injectRules ?? true),
            DIPLOMACY_MODEL_ID: modelId,
            DIPLOMACY_MODEL_API_FORMAT: modelConfig?.apiFormat ?? "converse_stream",
            DIPLOMACY_MODEL_ADDITIONAL_PARAMS: JSON.stringify(modelConfig?.additionalParams ?? {}),
            ...(modelConfig?.maxTokens !== undefined
              ? { DIPLOMACY_MODEL_MAX_TOKENS: String(modelConfig.maxTokens) }
              : {}),
            DIPLOMACY_ROLE: resourceName,
            DIPLOMACY_TOOL_NAMES: toolNames,
          },
          NetworkConfiguration: { NetworkMode: "PUBLIC" },
          ProtocolConfiguration: "HTTP",
          RoleArn: role.roleArn,
        },
      });
      const defaultPolicy = role.node.findChild("DefaultPolicy").node.defaultChild as CfnResource;
      runtime.addResourceDependency(defaultPolicy);
      runtime.addResourceDependency(memory);
      return runtime;
    };

    for (const power of POWERS) {
      const modelId = resolveModelId(power, deploymentConfig.powers[power].modelId);
      const runtime = createRuntime(power, createRuntimeRole(power, modelId), modelId, POWER_TOOLS);
      this.runtimeArns[power] = runtime.getAtt("AgentRuntimeArn").toString();
    }
    const narratorRuntime = createRuntime(
      "NARRATOR",
      createRuntimeRole("Narrator", NARRATOR_MODEL_ID),
      NARRATOR_MODEL_ID,
      "narrate",
    );
    this.narratorRuntimeArn = narratorRuntime.getAtt("AgentRuntimeArn").toString();
  }
}
