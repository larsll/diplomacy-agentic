import { Construct } from "constructs";

import { StageStack, StageStackProps } from "./stage-stack";

export class EngineStack extends StageStack {
  public constructor(scope: Construct, id: string, props: StageStackProps) {
    super(scope, id, props);
  }
}
