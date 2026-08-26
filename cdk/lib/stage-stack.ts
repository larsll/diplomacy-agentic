import { Stack, StackProps } from "aws-cdk-lib";
import { Construct } from "constructs";

export type DeploymentStageName = "dev" | "demo";

export interface StageStackProps extends StackProps {
  readonly stageName: DeploymentStageName;
}

export abstract class StageStack extends Stack {
  public readonly deploymentStage: DeploymentStageName;

  protected constructor(scope: Construct, id: string, props: StageStackProps) {
    super(scope, id, props);
    this.deploymentStage = props.stageName;
  }
}
