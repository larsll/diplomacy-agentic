import { CfnOutput, RemovalPolicy } from "aws-cdk-lib";
import * as certificatemanager from "aws-cdk-lib/aws-certificatemanager";
import * as cloudfront from "aws-cdk-lib/aws-cloudfront";
import * as origins from "aws-cdk-lib/aws-cloudfront-origins";
import * as route53 from "aws-cdk-lib/aws-route53";
import * as route53Targets from "aws-cdk-lib/aws-route53-targets";
import * as s3 from "aws-cdk-lib/aws-s3";
import { Construct } from "constructs";

import { StageStack, StageStackProps } from "./stage-stack";

export interface WebCustomDomainConfig {
  readonly domainName: string;
  // Hosted zone is assumed to already exist; this stack only creates alias records.
  readonly hostedZoneId: string;
  readonly hostedZoneName: string;
}

export interface WebStackProps extends StageStackProps {
  readonly customDomain?: WebCustomDomainConfig;
}

// S3 + CloudFront hosting for the Cloudscape SPA (docs/architecture/api-and-web.md).
export class WebStack extends StageStack {
  public readonly bucket: s3.Bucket;
  public readonly distribution: cloudfront.Distribution;
  public readonly originUrl: string;

  public constructor(scope: Construct, id: string, props: WebStackProps) {
    super(scope, id, props);

    this.bucket = new s3.Bucket(this, "SiteBucket", {
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      enforceSSL: true,
      removalPolicy: props.retain ? RemovalPolicy.RETAIN : RemovalPolicy.DESTROY,
      autoDeleteObjects: !props.retain,
    });

    const customDomain = validateCustomDomain(props.customDomain);
    const hostedZone = customDomain
      ? route53.HostedZone.fromHostedZoneAttributes(this, "HostedZone", {
          hostedZoneId: customDomain.hostedZoneId,
          zoneName: customDomain.hostedZoneName,
        })
      : undefined;
    const certificate = customDomain && hostedZone
      ? new certificatemanager.DnsValidatedCertificate(this, "SiteCertificate", {
          domainName: customDomain.domainName,
          hostedZone,
          region: "us-east-1",
        })
      : undefined;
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
      certificate,
      domainNames: customDomain ? [customDomain.domainName] : undefined,
    });

    if (customDomain && hostedZone) {
      new route53.ARecord(this, "SiteAliasRecord", {
        zone: hostedZone,
        recordName: customDomain.domainName,
        target: route53.RecordTarget.fromAlias(new route53Targets.CloudFrontTarget(this.distribution)),
      });
      new route53.AaaaRecord(this, "SiteAliasRecordIpv6", {
        zone: hostedZone,
        recordName: customDomain.domainName,
        target: route53.RecordTarget.fromAlias(new route53Targets.CloudFrontTarget(this.distribution)),
      });
    }

    this.originUrl = customDomain
      ? `https://${customDomain.domainName}`
      : `https://${this.distribution.distributionDomainName}`;

    new CfnOutput(this, "SiteUrl", { value: this.originUrl });
    new CfnOutput(this, "SiteBucketName", { value: this.bucket.bucketName });
    new CfnOutput(this, "DistributionId", { value: this.distribution.distributionId });
  }
}

function validateCustomDomain(
  customDomain: WebCustomDomainConfig | undefined,
): WebCustomDomainConfig | undefined {
  if (!customDomain) {
    return undefined;
  }
  if (!customDomain.domainName || !customDomain.hostedZoneId || !customDomain.hostedZoneName) {
    throw new Error(
      "customDomain requires domainName, hostedZoneId, and hostedZoneName when configured.",
    );
  }
  return customDomain;
}
