import { Environment, Stage, StageProps, Tags } from "aws-cdk-lib";
import { Construct } from "constructs";

import { AgentStack } from "./agent-stack";
import { ApiStack } from "./api-stack";
import { DataStack } from "./data-stack";
import { EngineStack } from "./engine-stack";
import { OrchestrationStack } from "./orchestration-stack";
import { DeploymentStageName, StageStack } from "./stage-stack";
import { WebStack } from "./web-stack";

export interface AiDiplomacyStageProps extends StageProps {
  readonly bundlePythonDependencies?: boolean;
  readonly env?: Environment;
  readonly stageName: DeploymentStageName;
  // Overridable so CDK tests can point at a fixture instead of the real deployment config.
  readonly gameConfigPath?: string;
}

export class AiDiplomacyStage extends Stage {
  public readonly applicationStacks: readonly StageStack[];

  public constructor(scope: Construct, id: string, props: AiDiplomacyStageProps) {
    super(scope, id, props);
    // Tags applied at the App level don't cross Stage boundaries, so the
    // aws:ResourceTag/Application condition in the scoped IAM policy needs it added here.
    Tags.of(this).add("Application", "ai-diplomacy");
    const dataStack = new DataStack(this, "Data", {
      env: props.env,
      stackName: `AiDiplomacy-Data-${props.stageName}`,
      stageName: props.stageName,
      gameConfigPath: props.gameConfigPath,
    });
    const engineStack = new EngineStack(this, "Engine", {
      env: props.env,
      stackName: `AiDiplomacy-Engine-${props.stageName}`,
      stageName: props.stageName,
    });
    const agentStack = new AgentStack(this, "Agent", {
      env: props.env,
      stackName: `AiDiplomacy-Agent-${props.stageName}`,
      stageName: props.stageName,
      bundlePythonDependencies: props.bundlePythonDependencies ?? true,
      gameConfigPath: props.gameConfigPath,
    });
    const orchestrationStack = new OrchestrationStack(this, "Orchestration", {
      env: props.env,
      stackName: `AiDiplomacy-Orchestration-${props.stageName}`,
      stageName: props.stageName,
      bundlePythonDependencies: props.bundlePythonDependencies ?? true,
      engineFunction: engineStack.engineFunction,
      framesTable: dataStack.framesTable,
      gamesTable: dataStack.gamesTable,
      harnessArns: agentStack.harnessArns,
      harnessBridge: agentStack.harnessBridge,
      narratorHarnessArn: agentStack.narratorHarnessArn,
    });
    const webStack = new WebStack(this, "Web", {
      env: props.env,
      stackName: `AiDiplomacy-Web-${props.stageName}`,
      stageName: props.stageName,
    });
    const apiStack = new ApiStack(this, "Api", {
      env: props.env,
      stackName: `AiDiplomacy-Api-${props.stageName}`,
      stageName: props.stageName,
      bundlePythonDependencies: props.bundlePythonDependencies ?? true,
      defaultGameConfigParameter: dataStack.defaultGameConfigParameter,
      framesTable: dataStack.framesTable,
      gamesTable: dataStack.gamesTable,
      gameStateMachine: orchestrationStack.gameStateMachine,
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
