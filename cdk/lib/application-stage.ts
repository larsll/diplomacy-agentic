import { Environment, Stage, StageProps, Tags } from "aws-cdk-lib";
import { Construct } from "constructs";

import { AgentStack } from "./agent-stack";
import { ApiStack } from "./api-stack";
import { DataStack } from "./data-stack";
import { EngineStack } from "./engine-stack";
import {
  ExternalProviderBinding,
  enabledProviderNames,
  validateExternalProviders,
} from "./external-providers";
import { OrchestrationStack } from "./orchestration-stack";
import { StageStack } from "./stage-stack";
import { WebStack } from "./web-stack";

export interface AiDiplomacyStageProps extends StageProps {
  readonly bundlePythonDependencies?: boolean;
  readonly env?: Environment;
  readonly namespace: string;
  // Whether stateful resources (S3 bucket, Cognito user pool) survive stack deletion.
  readonly retain?: boolean;
  // Overridable so CDK tests can point at a fixture instead of the real deployment config.
  readonly gameConfigPath?: string;
  readonly modelCatalogPath?: string;
  // Opt-in external model providers (ARN references to pre-created Secrets Manager secrets).
  readonly externalProviders?: Readonly<Record<string, ExternalProviderBinding>>;
  // Optional registered domain (e.g. "example.com"); the SPA is served from
  // `diplomacy-\u003cnamespace\u003e.\u003cwebDomainName\u003e` against the existing Route 53 hosted zone.
  readonly webDomainName?: string;
  // Seconds without a new frame after which an in-flight game is reported as HUNG (API default
  // 3600). Lower it to exercise the hung-game paths on a test deployment.
  readonly hungAfterSeconds?: number;
}

export class AiDiplomacyStage extends Stage {
  public readonly applicationStacks: readonly StageStack[];

  public constructor(scope: Construct, id: string, props: AiDiplomacyStageProps) {
    super(scope, id, props);
    // Tags applied at the App level don't cross Stage boundaries, so the
    // aws:ResourceTag/Application condition in the scoped IAM policy needs it added here.
    Tags.of(this).add("Application", "ai-diplomacy");
    const externalProviders = validateExternalProviders(props.externalProviders);
    const dataStack = new DataStack(this, "Data", {
      env: props.env,
      stackName: `AiDiplomacy-Data-${props.namespace}`,
      namespace: props.namespace,
      retain: props.retain,
      gameConfigPath: props.gameConfigPath,
    });
    const engineStack = new EngineStack(this, "Engine", {
      env: props.env,
      stackName: `AiDiplomacy-Engine-${props.namespace}`,
      namespace: props.namespace,
      retain: props.retain,
    });
    const agentStack = new AgentStack(this, "Agent", {
      env: props.env,
      stackName: `AiDiplomacy-Agent-${props.namespace}`,
      namespace: props.namespace,
      retain: props.retain,
      bundlePythonDependencies: props.bundlePythonDependencies ?? true,
      gameConfigPath: props.gameConfigPath,
      modelCatalogPath: props.modelCatalogPath,
      externalProviders,
    });
    const orchestrationStack = new OrchestrationStack(this, "Orchestration", {
      env: props.env,
      stackName: `AiDiplomacy-Orchestration-${props.namespace}`,
      namespace: props.namespace,
      retain: props.retain,
      bundlePythonDependencies: props.bundlePythonDependencies ?? true,
      engineFunction: engineStack.engineFunction,
      framesTable: dataStack.framesTable,
      gamesTable: dataStack.gamesTable,
      runtimeArns: agentStack.runtimeArns,
      narratorRuntimeArn: agentStack.narratorRuntimeArn,
    });
    const webStack = new WebStack(this, "Web", {
      env: props.env,
      stackName: `AiDiplomacy-Web-${props.namespace}`,
      namespace: props.namespace,
      retain: props.retain,
      webDomainName: props.webDomainName,
    });
    const apiStack = new ApiStack(this, "Api", {
      env: props.env,
      stackName: `AiDiplomacy-Api-${props.namespace}`,
      namespace: props.namespace,
      retain: props.retain,
      bundlePythonDependencies: props.bundlePythonDependencies ?? true,
      defaultGameConfigParameter: dataStack.defaultGameConfigParameter,
      framesTable: dataStack.framesTable,
      gamesTable: dataStack.gamesTable,
      gameStateMachine: orchestrationStack.gameStateMachine,
      enabledExternalProviders: enabledProviderNames(externalProviders),
      hungAfterSeconds: props.hungAfterSeconds,
      webOriginUrl: webStack.originUrl,
    });
    this.applicationStacks = [
      dataStack,
      engineStack,
      agentStack,
      orchestrationStack,
      apiStack,
      webStack,
    ];
  }
}
