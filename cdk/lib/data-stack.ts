import { AttributeType, BillingMode, Table, TableEncryption } from "aws-cdk-lib/aws-dynamodb";
import * as ssm from "aws-cdk-lib/aws-ssm";
import { RemovalPolicy } from "aws-cdk-lib";
import { Construct } from "constructs";
import { readFileSync } from "node:fs";
import { join } from "node:path";

import { StageStack, StageStackProps } from "./stage-stack";

export interface DataStackProps extends StageStackProps {
  // Overridable so CDK tests can point at a fixture instead of the real deployment config.
  readonly gameConfigPath?: string;
}

export class DataStack extends StageStack {
  public readonly defaultGameConfigParameter: ssm.StringParameter;
  public readonly gamesTable: Table;
  public readonly framesTable: Table;

  public constructor(scope: Construct, id: string, props: DataStackProps) {
    super(scope, id, props);

    this.gamesTable = this.createTable("Games");
    this.gamesTable.addGlobalSecondaryIndex({
      indexName: "ByCreatedAt",
      partitionKey: { name: "recordType", type: AttributeType.STRING },
      sortKey: { name: "createdAt", type: AttributeType.STRING },
    });
    this.framesTable = this.createTable("Frames");
    this.defaultGameConfigParameter = new ssm.StringParameter(this, "DefaultGameConfig", {
      parameterName: `/ai-diplomacy/${props.namespace}/default-game-config`,
      stringValue: readFileSync(
        props.gameConfigPath ?? join(__dirname, "../../lib/config/default-game-config.json"),
        "utf8",
      ),
    });
  }

  private createTable(tableName: string): Table {
    return new Table(this, tableName, {
      partitionKey: { name: "PK", type: AttributeType.STRING },
      sortKey: { name: "SK", type: AttributeType.STRING },
      billingMode: BillingMode.PAY_PER_REQUEST,
      encryption: TableEncryption.AWS_MANAGED,
      pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true },
      removalPolicy: RemovalPolicy.RETAIN,
    });
  }
}
