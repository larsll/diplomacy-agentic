import { Environment, Stage, StageProps } from "aws-cdk-lib";
import { Construct } from "constructs";

import { AgentStack } from "./agent-stack";
import { ApiStack } from "./api-stack";
import { DataStack } from "./data-stack";
import { EngineStack } from "./engine-stack";
import { OrchestrationStack } from "./orchestration-stack";
import { DeploymentStageName, StageStack, StageStackProps } from "./stage-stack";
import { WebStack } from "./web-stack";

export interface AiDiplomacyStageProps extends StageProps {
  readonly env?: Environment;
  readonly stageName: DeploymentStageName;
}

type StackConstructor = new (scope: Construct, id: string, props: StageStackProps) => StageStack;

const STACKS: ReadonlyArray<readonly [string, StackConstructor]> = [
  ["Data", DataStack],
  ["Engine", EngineStack],
  ["Agent", AgentStack],
  ["Orchestration", OrchestrationStack],
  ["Api", ApiStack],
  ["Web", WebStack],
];

export class AiDiplomacyStage extends Stage {
  public readonly applicationStacks: readonly StageStack[];

  public constructor(scope: Construct, id: string, props: AiDiplomacyStageProps) {
    super(scope, id, props);
    this.applicationStacks = STACKS.map(
      ([name, StackType]) =>
        new StackType(this, name, {
          env: props.env,
          stackName: `AiDiplomacy-${name}-${props.stageName}`,
          stageName: props.stageName,
        }),
    );
  }
}
