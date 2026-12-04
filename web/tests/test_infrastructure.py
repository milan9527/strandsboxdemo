#!/usr/bin/env python3
"""Read-only verification of the deployed private origins and service boundaries."""
import json
from pathlib import Path
import urllib.error
import urllib.request

import boto3

ROOT = Path(__file__).resolve().parents[2]


def main():
    state = json.loads((ROOT / ".local/web-deployment.json").read_text())
    region = state["region"]
    cf = boto3.client("cloudfront", region_name=region)
    config = cf.get_distribution_config(Id=state["distribution_id"])["DistributionConfig"]
    origins = {item["Id"]: item for item in config["Origins"]["Items"]}
    assert origins["frontend"]["OriginAccessControlId"] == state["oac_id"]
    oac = cf.get_origin_access_control(Id=state["oac_id"])["OriginAccessControl"]["OriginAccessControlConfig"]
    assert oac["SigningBehavior"] == "always" and oac["SigningProtocol"] == "sigv4"
    assert origins["api"]["VpcOriginConfig"]["VpcOriginId"] == state["vpc_origin"]
    api = next(item for item in config["CacheBehaviors"]["Items"] if item["PathPattern"] == "/api/*")
    cache = cf.get_cache_policy(Id=api["CachePolicyId"])["CachePolicy"]["CachePolicyConfig"]
    assert cache["MaxTTL"] == cache["MinTTL"] == 0

    s3 = boto3.client("s3", region_name=region)
    assert all(s3.get_public_access_block(Bucket=state["bucket"])["PublicAccessBlockConfiguration"].values())
    policy = json.loads(s3.get_bucket_policy(Bucket=state["bucket"])["Policy"])
    statement = policy["Statement"][0]
    assert statement["Principal"] == {"Service": "cloudfront.amazonaws.com"}
    assert statement["Condition"]["StringEquals"]["AWS:SourceArn"] == state["distribution_arn"]
    try:
        urllib.request.urlopen(f"https://{state['bucket']}.s3.{region}.amazonaws.com/index.html", timeout=15)
    except urllib.error.HTTPError as error:
        assert error.code == 403
    else:
        raise AssertionError("S3 source is publicly accessible")

    elb = boto3.client("elbv2", region_name=region)
    alb = elb.describe_load_balancers(LoadBalancerArns=[state["alb_arn"]])["LoadBalancers"][0]
    assert alb["Scheme"] == "internal" and alb["VpcId"] == state["vpc_id"]
    ec2 = boto3.client("ec2", region_name=region)
    vpc = ec2.describe_vpcs(VpcIds=[state["vpc_id"]])["Vpcs"][0]
    assert {tag["Key"]: tag["Value"] for tag in vpc["Tags"]}["Project"] == "FinanceBoxWeb"
    assert not vpc["IsDefault"]
    groups = ec2.describe_security_groups(GroupIds=[state["alb_sg"], state["task_sg"]])["SecurityGroups"]
    for group in groups:
        rules = group["IpPermissions"]
        assert len(rules) == 1 and not rules[0].get("IpRanges") and not rules[0].get("Ipv6Ranges")
        source = rules[0]["UserIdGroupPairs"][0]["GroupId"]
        if group["GroupId"] == state["task_sg"]:
            assert rules[0]["FromPort"] == rules[0]["ToPort"] == 8000 and source == state["alb_sg"]
        else:
            assert rules[0]["FromPort"] == rules[0]["ToPort"] == 80
            source_group = ec2.describe_security_groups(GroupIds=[source])["SecurityGroups"][0]
            assert source_group["GroupName"] == "CloudFront-VPCOrigins-Service-SG"
    health = elb.describe_target_health(TargetGroupArn=state["target_group"])["TargetHealthDescriptions"]
    assert any(target["TargetHealth"]["State"] == "healthy" for target in health)

    pool = boto3.client("cognito-idp", region_name=region).describe_user_pool(UserPoolId=state["user_pool"])["UserPool"]
    assert pool["AdminCreateUserConfig"]["AllowAdminCreateUserOnly"]
    task = boto3.client("ecs", region_name=region).describe_task_definition(taskDefinition=state["task_definition"])["taskDefinition"]
    assert task["runtimePlatform"]["cpuArchitecture"] == "ARM64"
    assert task["containerDefinitions"][0]["readonlyRootFilesystem"]
    assert task["containerDefinitions"][0]["user"] == "10001"
    report = {"status": "PASS", "url": state["url"], "checks": [
        "S3 OAC signs every request", "S3 anonymous access returns 403", "S3 policy binds exact distribution",
        "API caching disabled", "CloudFront VPC origin", "internal ALB",
        "ALB only accepts CloudFront service SG", "ECS only accepts ALB SG",
        "ECS target healthy", "Cognito public registration disabled", "ARM64 non-root read-only ECS container"]}
    output = ROOT / ".local/web-test"
    output.mkdir(exist_ok=True)
    (output / "infrastructure.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
