import { readFileSync } from "node:fs";
import { join } from "node:path";

import { CfnResource, RemovalPolicy, SecretValue, Stack } from "aws-cdk-lib";
import { DockerImageAsset, Platform } from "aws-cdk-lib/aws-ecr-assets";
import * as iam from "aws-cdk-lib/aws-iam";
import * as secretsmanager from "aws-cdk-lib/aws-secretsmanager";
import { Construct } from "constructs";

import {
  ExternalProviderBinding,
  enabledProviderNames,
  loadProviderRegistry,
  managedSecretName,
  validateExternalProviders,
} from "./external-providers";
import { StageStack, StageStackProps } from "./stage-stack";

const POWERS = ["AUSTRIA", "ENGLAND", "FRANCE", "GERMANY", "ITALY", "RUSSIA", "TURKEY"];
const POWER_TOOLS = "submit_orders,send_messages,end_negotiation,diary_entry";
const NARRATOR_MODEL_ID = "global.anthropic.claude-haiku-5-5";

export interface AgentStackProps extends StageStackProps {
  readonly bundlePythonDependencies?: boolean;
  readonly gameConfigPath?: string;
  readonly modelCatalogPath?: string;
  // Opt-in external model providers, keyed by provider name. Secrets are referenced by ARN only.
  readonly externalProviders?: Readonly<Record<string, ExternalProviderBinding>>;
}

interface DeploymentPowerConfig {
  readonly provider?: string;
  readonly modelId: string;
}

interface DeploymentGameConfig {
  readonly powers: Record<string, DeploymentPowerConfig>;
}

interface ModelCatalogEntry {
  readonly provider: string;
  readonly apiFormat?: string;
  readonly modelId: string;
}

interface ModelRef {
  readonly provider: string;
  readonly modelId: string;
}

const modelKey = (provider: string, modelId: string): string => `${provider}/${modelId}`;

const providerConstructId = (provider: string): string =>
  provider
    .split("-")
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join("");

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
    const providerRegistry = loadProviderRegistry();
    const externalProviders = validateExternalProviders(props.externalProviders, providerRegistry);
    const enabledProviders = enabledProviderNames(externalProviders);
    for (const entry of modelCatalog) {
      if (!Object.hasOwn(providerRegistry, entry.provider)) {
        throw new Error(
          `Model catalog entry ${entry.modelId} has unknown provider ${entry.provider}`,
        );
      }
    }
    // A modelId may repeat across providers, so the pair is the catalog identity.
    const modelCatalogByKey = new Map(
      modelCatalog.map((entry) => [modelKey(entry.provider, entry.modelId), entry]),
    );
    // Only AWS-hosted providers are authorized through Bedrock IAM; external model IDs
    // (e.g. `org/model:together`) must never be turned into Bedrock resource ARNs.
    const bedrockCatalog = modelCatalog.filter(
      (entry) => providerRegistry[entry.provider].external !== true,
    );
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
    const uniqueCatalogProvider = (modelId: string, subject: string): ModelRef => {
      const candidates = modelCatalog.filter((entry) => entry.modelId === modelId);
      if (candidates.length === 0) {
        throw new Error(`${subject} model ${modelId} is not in the model catalog`);
      }
      if (candidates.length > 1) {
        throw new Error(
          `${subject} model ${modelId} is offered by several providers ` +
            `(${candidates.map((entry) => entry.provider).join(", ")}); specify the provider`,
        );
      }
      return { provider: candidates[0].provider, modelId };
    };
    // Context overrides: agentModelId[:<power>] and agentModelProvider[:<power>].
    const resolveModel = (power: string, configured: DeploymentPowerConfig): ModelRef => {
      const contextValue = (key: string): string | undefined =>
        (this.node.tryGetContext(`${key}:${power}`) as string | undefined) ??
        (this.node.tryGetContext(key) as string | undefined);
      const modelIdOverride = contextValue("agentModelId");
      const providerOverride = contextValue("agentModelProvider");
      const modelId = modelIdOverride ?? configured.modelId;
      const provider = providerOverride ?? configured.provider;
      if (provider !== undefined) {
        if (modelCatalogByKey.has(modelKey(provider, modelId))) {
          return { provider, modelId };
        }
        if (providerOverride !== undefined || modelIdOverride === undefined) {
          throw new Error(
            `Runtime ${power} default model ${modelId} with provider ${provider} ` +
              "is not in the model catalog",
          );
        }
      }
      return uniqueCatalogProvider(modelId, `Runtime ${power} default`);
    };
    const narratorModel = uniqueCatalogProvider(NARRATOR_MODEL_ID, "Narrator");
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
      if (bedrockCatalog.length > 0) {
        role.addToPolicy(
          new iam.PolicyStatement({
            actions: ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
            resources: bedrockCatalog.flatMap((entry) => bedrockModelResources(entry.modelId)),
          }),
        );
      }
      const servesRuntimeOpenAiModels = bedrockCatalog.some(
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
      if (bedrockCatalog.some((entry) => entry.provider === "bedrock-mantle")) {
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
    // Only the shared runtime role may read the enabled providers' API-key secrets, and only by
    // exact ARN; the key value itself is never read at synth time or placed in the template.
    const providerSecretArnByName: Record<string, string> = {};
    for (const provider of enabledProviders) {
      const { secretArn: importedArn, kmsKeyArn } = externalProviders[provider];
      // A created secret holds an empty key until the operator stores the real one; until then the
      // runtime treats the provider as not configured. CloudFormation never rewrites the value
      // because the template value does not change.
      const secretArn =
        importedArn ??
        new secretsmanager.Secret(this, `ProviderSecret${providerConstructId(provider)}`, {
          secretName: managedSecretName(this.namespace, provider),
          description: `API key for the ${providerRegistry[provider].label} model provider`,
          secretObjectValue: { apiKey: SecretValue.unsafePlainText("") },
          removalPolicy: this.retain ? RemovalPolicy.RETAIN : RemovalPolicy.DESTROY,
        }).secretArn;
      providerSecretArnByName[provider] = secretArn;
      runtimeRole.addToPolicy(
        new iam.PolicyStatement({
          actions: ["secretsmanager:GetSecretValue"],
          resources: [secretArn],
        }),
      );
      if (kmsKeyArn !== undefined) {
        runtimeRole.addToPolicy(
          new iam.PolicyStatement({
            actions: ["kms:Decrypt"],
            resources: [kmsKeyArn],
            conditions: {
              StringEquals: {
                "kms:ViaService": `secretsmanager.${Stack.of(this).region}.amazonaws.com`,
                "kms:EncryptionContext:SecretARN": secretArn,
              },
            },
          }),
        );
      }
    }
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
    const providerSecretArns = Stack.of(this).toJsonString(providerSecretArnByName);
    const createRuntime = (
      resourceName: string,
      model: ModelRef,
      toolNames: string,
    ): CfnResource => {
      const runtime = new CfnResource(this, `${resourceName}Runtime`, {
        type: "AWS::BedrockAgentCore::Runtime",
        properties: {
          AgentRuntimeName: `Diplomacy${stageLabel}${resourceName}`,
          AgentRuntimeArtifact: {
            ContainerConfiguration: { ContainerUri: runtimeImage.imageUri },
          },
          EnvironmentVariables: {
            DIPLOMACY_ENABLED_EXTERNAL_PROVIDERS: enabledProviders.join(","),
            DIPLOMACY_MEMORY_ID: memory.ref,
            DIPLOMACY_MODEL_ID: model.modelId,
            DIPLOMACY_MODEL_PROVIDER: model.provider,
            DIPLOMACY_PROVIDER_SECRET_ARNS: providerSecretArns,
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
      const model = resolveModel(power, deploymentConfig.powers[power]);
      const runtime = createRuntime(power, model, POWER_TOOLS);
      this.runtimeArns[power] = runtime.getAtt("AgentRuntimeArn").toString();
    }
    const narratorRuntime = createRuntime("NARRATOR", narratorModel, "narrate");
    this.narratorRuntimeArn = narratorRuntime.getAtt("AgentRuntimeArn").toString();
  }
}
