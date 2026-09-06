import { CfnOutput, RemovalPolicy } from "aws-cdk-lib";
import * as cloudfront from "aws-cdk-lib/aws-cloudfront";
import * as origins from "aws-cdk-lib/aws-cloudfront-origins";
import * as s3 from "aws-cdk-lib/aws-s3";
import { Construct } from "constructs";

import { StageStack, StageStackProps } from "./stage-stack";

// S3 + CloudFront hosting for the Cloudscape SPA (docs/architecture/api-and-web.md). No custom
// domain yet (deferred; see docs/deferred-work.md); `dev` runs on the default CloudFront domain.
export class WebStack extends StageStack {
  public readonly bucket: s3.Bucket;
  public readonly distribution: cloudfront.Distribution;
  public readonly originUrl: string;

  public constructor(scope: Construct, id: string, props: StageStackProps) {
    super(scope, id, props);

    this.bucket = new s3.Bucket(this, "SiteBucket", {
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      enforceSSL: true,
      removalPolicy: props.retain ? RemovalPolicy.RETAIN : RemovalPolicy.DESTROY,
      autoDeleteObjects: !props.retain,
    });

    this.distribution = new cloudfront.Distribution(this, "Distribution", {
      defaultRootObject: "index.html",
      defaultBehavior: {
        origin: origins.S3BucketOrigin.withOriginAccessControl(this.bucket),
        viewerProtocolPolicy: cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
      },
      // Single-page app: unknown paths (client-side routes) and denied S3 keys both
      // fall back to index.html so React Router can take over.
      errorResponses: [
        { httpStatus: 403, responseHttpStatus: 200, responsePagePath: "/index.html" },
        { httpStatus: 404, responseHttpStatus: 200, responsePagePath: "/index.html" },
      ],
    });

    this.originUrl = `https://${this.distribution.distributionDomainName}`;

    new CfnOutput(this, "SiteUrl", { value: this.originUrl });
    new CfnOutput(this, "SiteBucketName", { value: this.bucket.bucketName });
    new CfnOutput(this, "DistributionId", { value: this.distribution.distributionId });
  }
}
