import { readFileSync } from "node:fs";

import { CfnResource, Stack } from "aws-cdk-lib";
import * as iam from "aws-cdk-lib/aws-iam";
import { Construct } from "constructs";

import { StageStack, StageStackProps } from "./stage-stack";

const POWERS = ["AUSTRIA", "ENGLAND", "FRANCE", "GERMANY", "ITALY", "RUSSIA", "TURKEY"];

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

export class AgentStack extends StageStack {
  public constructor(scope: Construct, id: string, props: StageStackProps) {
    super(scope, id, props);

    const deploymentConfig = JSON.parse(
      readFileSync(`${__dirname}/../../config/default-game-config.json`, "utf8"),
    ) as DeploymentGameConfig;
    const rulesLayer = readFileSync(
      `${__dirname}/../../agents/prompts/rules_layer.md`,
      "utf8",
    ).trim();
    const personaTemplate = readFileSync(
      `${__dirname}/../../agents/prompts/persona_template.md`,
      "utf8",
    ).trim();
    const actions = JSON.parse(
      readFileSync(`${__dirname}/../../agents/schema/actions.json`, "utf8"),
    ) as HarnessAction[];
    const stageLabel = props.stageName === "dev" ? "Dev" : "Demo";
    const memory = new CfnResource(this, "AgentMemory", {
      type: "AWS::BedrockAgentCore::Memory",
      properties: {
        Name: `Diplomacy${stageLabel}Memory`,
        Description: "Private per-power Diplomacy agent memory.",
        EventExpiryDuration: 30,
      },
    });
    for (const power of POWERS) {
      const powerConfig = deploymentConfig.powers[power];
      const harnessRole = new iam.Role(this, `${power}HarnessRole`, {
        assumedBy: new iam.ServicePrincipal("bedrock-agentcore.amazonaws.com"),
      });
      harnessRole.addToPolicy(
        new iam.PolicyStatement({
          actions: ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
          resources: [
            `arn:${Stack.of(this).partition}:bedrock:${Stack.of(this).region}::foundation-model/${powerConfig.modelId}`,
          ],
        }),
      );
      const harness = new CfnResource(this, `${power}Harness`, {
        type: "AWS::BedrockAgentCore::Harness",
        properties: {
          HarnessName: `Diplomacy${stageLabel}${power}`,
          ExecutionRoleArn: harnessRole.roleArn,
          Model: {
            BedrockModelConfig: {
              ModelId: powerConfig.modelId,
            },
          },
          SystemPrompt: [
            {
              Text: `${rulesLayer}\n\n${personaTemplate.replace("{power}", power)}`,
            },
          ],
          Memory: {
            AgentCoreMemoryConfiguration: {
              Arn: memory.getAtt("MemoryArn"),
              MessagesCount: 20,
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
        },
      });
      harness.addResourceDependency(memory);
    }
  }
}
