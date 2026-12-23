#!/usr/bin/env python3
"""Deploy the web demo using AWS APIs: private S3/OAC, CloudFront, Cognito, ECS and DynamoDB."""
import argparse
import base64
import hashlib
import json
import mimetypes
from pathlib import Path
import secrets
import string
import subprocess
import tempfile
import time

import boto3
from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / ".local/web-deployment.json"
NAME = "finance-box-web"
TAGS = {"Project": "FinanceBoxWeb", "ManagedBy": "finance-box-web-api"}
TAG_LIST = [{"Key": k, "Value": v} for k, v in TAGS.items()]


def save(state):
    STATE.parent.mkdir(exist_ok=True)
    temp = STATE.with_suffix(".tmp")
    temp.write_text(json.dumps(state, indent=2) + "\n")
    temp.replace(STATE)


def wait(label, check, seconds=900):
    deadline = time.monotonic() + seconds
    last = None
    while time.monotonic() < deadline:
        ready, status = check()
        if status != last:
            print(f"{label}: {status}", flush=True)
            last = status
        if ready:
            return
        time.sleep(10)
    raise TimeoutError(f"{label} not ready; resource IDs retained in {STATE}")


class Deployment:
    def __init__(self, region):
        self.region = region
        self.clients = {}
        self.state = json.loads(STATE.read_text()) if STATE.exists() else {}
        account = self.client("sts").get_caller_identity()["Account"]
        if self.state and (self.state["account"] != account or self.state["region"] != region):
            raise ValueError("Deployment state belongs to another AWS account or region")
        if not self.state:
            self.state.update(account=account, region=region)
            save(self.state)

    def client(self, service):
        if service not in self.clients:
            self.clients[service] = boto3.client(service, region_name=self.region)
        return self.clients[service]

    def record(self, **values):
        self.state.update(values)
        save(self.state)

    def foundation(self):
        s = self.state
        ec2 = self.client("ec2")
        if s.get("vpc_id") and s.get("network_mode") != "isolated":
            raise RuntimeError("Existing shared network: use isolate_network to migrate this demo first")
        if not s.get("vpc_id"):
            vpc = ec2.create_vpc(CidrBlock="10.88.0.0/16",
                TagSpecifications=[{"ResourceType": "vpc", "Tags": TAG_LIST}])["Vpc"]
            self.record(vpc_id=vpc["VpcId"], vpc_cidr=vpc["CidrBlock"], network_mode="isolated")
            ec2.modify_vpc_attribute(VpcId=s["vpc_id"], EnableDnsSupport={"Value": True})
            ec2.modify_vpc_attribute(VpcId=s["vpc_id"], EnableDnsHostnames={"Value": True})
        if not s.get("internet_gateway"):
            gateway = ec2.create_internet_gateway(
                TagSpecifications=[{"ResourceType": "internet-gateway", "Tags": TAG_LIST}])["InternetGateway"]
            self.record(internet_gateway=gateway["InternetGatewayId"])
            ec2.attach_internet_gateway(InternetGatewayId=s["internet_gateway"], VpcId=s["vpc_id"])
        if not s.get("subnets"):
            zones = sorted(z["ZoneName"] for z in ec2.describe_availability_zones(
                Filters=[{"Name": "state", "Values": ["available"]}, {"Name": "zone-type", "Values": ["availability-zone"]}])["AvailabilityZones"])
            if len(zones) < 2:
                raise ValueError("Need two availability zones")
            subnets = []
            for index, zone in enumerate(zones[:2]):
                subnet = ec2.create_subnet(VpcId=s["vpc_id"], CidrBlock=f"10.88.{index}.0/24",
                    AvailabilityZone=zone, TagSpecifications=[{"ResourceType": "subnet", "Tags": TAG_LIST}])["Subnet"]
                subnets.append(subnet["SubnetId"])
                ec2.modify_subnet_attribute(SubnetId=subnet["SubnetId"], MapPublicIpOnLaunch={"Value": True})
            self.record(subnets=subnets)
        if not s.get("route_table"):
            table = ec2.create_route_table(VpcId=s["vpc_id"],
                TagSpecifications=[{"ResourceType": "route-table", "Tags": TAG_LIST}])["RouteTable"]
            ec2.create_route(RouteTableId=table["RouteTableId"], DestinationCidrBlock="0.0.0.0/0",
                             GatewayId=s["internet_gateway"])
            for subnet in s["subnets"]:
                ec2.associate_route_table(RouteTableId=table["RouteTableId"], SubnetId=subnet)
            self.record(route_table=table["RouteTableId"])
        if not s.get("alb_sg"):
            for key, suffix in (("alb_sg", "alb"), ("task_sg", "tasks")):
                group = ec2.create_security_group(
                    GroupName=f"{NAME}-{suffix}", Description=f"Private demo {suffix}",
                    VpcId=s["vpc_id"], TagSpecifications=[{"ResourceType": "security-group", "Tags": TAG_LIST}])
                self.record(**{key: group["GroupId"]})
            ec2.authorize_security_group_ingress(GroupId=s["alb_sg"], IpPermissions=[{
                "IpProtocol": "tcp", "FromPort": 80, "ToPort": 80,
                "IpRanges": [{"CidrIp": s["vpc_cidr"], "Description": "CloudFront VPC origin bootstrap"}]}])
            ec2.authorize_security_group_ingress(GroupId=s["task_sg"], IpPermissions=[{
                "IpProtocol": "tcp", "FromPort": 8000, "ToPort": 8000,
                "UserIdGroupPairs": [{"GroupId": s["alb_sg"]}]}])
        elb = self.client("elbv2")
        if not s.get("alb_arn"):
            alb = elb.create_load_balancer(Name=NAME + "-private", Subnets=s["subnets"],
                SecurityGroups=[s["alb_sg"]], Scheme="internal", Type="application",
                IpAddressType="ipv4", Tags=TAG_LIST)["LoadBalancers"][0]
            self.record(alb_arn=alb["LoadBalancerArn"], alb_dns=alb["DNSName"])
        if not s.get("target_group"):
            group = elb.create_target_group(Name=NAME + "-private", Protocol="HTTP", Port=8000, VpcId=s["vpc_id"],
                TargetType="ip", HealthCheckPath="/health", HealthCheckIntervalSeconds=15,
                HealthyThresholdCount=2, UnhealthyThresholdCount=3,
                Matcher={"HttpCode": "200"}, Tags=TAG_LIST)["TargetGroups"][0]
            self.record(target_group=group["TargetGroupArn"])
            listener = elb.create_listener(LoadBalancerArn=s["alb_arn"], Protocol="HTTP", Port=80,
                DefaultActions=[{"Type": "forward", "TargetGroupArn": s["target_group"]}])["Listeners"][0]
            self.record(listener_arn=listener["ListenerArn"])
        if not s.get("secret_arn"):
            password = "Fb9!" + "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(22))
            values = {"username": "demo", "password": password, "origin_key": secrets.token_urlsafe(48)}
            response = self.client("secretsmanager").create_secret(
                Name=NAME + "/credentials", SecretString=json.dumps(values), Tags=TAG_LIST)
            self.record(secret_arn=response["ARN"])
            login = ROOT / ".local/web-login.json"
            login.touch(mode=0o600)
            login.chmod(0o600)
            login.write_text(json.dumps({k: values[k] for k in ("username", "password")}, indent=2) + "\n")
        cognito = self.client("cognito-idp")
        if not s.get("user_pool"):
            pool = cognito.create_user_pool(PoolName=NAME,
                Policies={"PasswordPolicy": {"MinimumLength": 14, "RequireUppercase": True,
                    "RequireLowercase": True, "RequireNumbers": True, "RequireSymbols": True}},
                AdminCreateUserConfig={"AllowAdminCreateUserOnly": True},
                UsernameConfiguration={"CaseSensitive": False}, MfaConfiguration="OFF", UserPoolTags=TAGS)["UserPool"]
            self.record(user_pool=pool["Id"], user_pool_arn=pool["Arn"])
        if not s.get("client_id"):
            app = cognito.create_user_pool_client(UserPoolId=s["user_pool"], ClientName=NAME,
                GenerateSecret=False, ExplicitAuthFlows=["ALLOW_USER_PASSWORD_AUTH", "ALLOW_REFRESH_TOKEN_AUTH"],
                PreventUserExistenceErrors="ENABLED", EnableTokenRevocation=True,
                AccessTokenValidity=1, IdTokenValidity=1,
                TokenValidityUnits={"AccessToken": "hours", "IdToken": "hours"})["UserPoolClient"]
            self.record(client_id=app["ClientId"])
        if not s.get("login_ready"):
            values = self.secret()
            try:
                cognito.admin_create_user(UserPoolId=s["user_pool"], Username=values["username"],
                    MessageAction="SUPPRESS", TemporaryPassword=values["password"])
            except cognito.exceptions.UsernameExistsException:
                pass
            cognito.admin_set_user_password(UserPoolId=s["user_pool"], Username=values["username"],
                                            Password=values["password"], Permanent=True)
            self.record(login_ready=True)
        ddb = self.client("dynamodb")
        if not s.get("table"):
            table = ddb.create_table(TableName="FinanceBoxWeb",
                KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
                AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"},
                                      {"AttributeName": "sk", "AttributeType": "S"}],
                BillingMode="PAY_PER_REQUEST", Tags=TAG_LIST)["TableDescription"]
            self.record(table=table["TableName"], table_arn=table["TableArn"])
            ddb.get_waiter("table_exists").wait(TableName=s["table"])
            ddb.update_time_to_live(TableName=s["table"],
                                   TimeToLiveSpecification={"Enabled": True, "AttributeName": "expires_at"})
        if not s.get("bucket"):
            bucket = f"{NAME}-{s['account']}-{self.region}"
            kwargs = {} if self.region == "us-east-1" else {"CreateBucketConfiguration": {"LocationConstraint": self.region}}
            self.client("s3").create_bucket(Bucket=bucket, **kwargs)
            self.record(bucket=bucket)
            self.client("s3").put_public_access_block(Bucket=bucket, PublicAccessBlockConfiguration={
                "BlockPublicAcls": True, "IgnorePublicAcls": True, "BlockPublicPolicy": True, "RestrictPublicBuckets": True})
            self.client("s3").put_bucket_ownership_controls(Bucket=bucket,
                OwnershipControls={"Rules": [{"ObjectOwnership": "BucketOwnerEnforced"}]})
            self.client("s3").put_bucket_encryption(Bucket=bucket, ServerSideEncryptionConfiguration={
                "Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}]})
            self.client("s3").put_bucket_tagging(Bucket=bucket, Tagging={"TagSet": TAG_LIST})
        if not s.get("repository"):
            repo = self.client("ecr").create_repository(repositoryName=NAME,
                imageTagMutability="IMMUTABLE", imageScanningConfiguration={"scanOnPush": True},
                tags=TAG_LIST)["repository"]
            self.record(repository=repo["repositoryUri"], repository_arn=repo["repositoryArn"])
        if not s.get("vpc_origin"):
            wait("Internal ALB", lambda: self.alb_ready())
            origin = self.client("cloudfront").create_vpc_origin(VpcOriginEndpointConfig={
                "Name": NAME + "-private", "Arn": s["alb_arn"], "HTTPPort": 80, "HTTPSPort": 443,
                "OriginProtocolPolicy": "http-only", "OriginSslProtocols": {"Quantity": 1, "Items": ["TLSv1.2"]}
            }, Tags={"Items": TAG_LIST})["VpcOrigin"]
            self.record(vpc_origin=origin["Id"])
        print("Foundation ready; CloudFront VPC origin is provisioning.", flush=True)

    def isolate_network(self):
        """Migrate this demo's origins out of a shared VPC; retain old IDs for cleanup."""
        if not self.state.get("legacy_network") and self.state.get("network_mode") != "isolated":
            keys = ("vpc_id", "vpc_cidr", "subnets", "alb_sg", "task_sg", "alb_arn", "alb_dns",
                    "target_group", "listener_arn", "vpc_origin", "origin_sg_restricted")
            legacy = {key: self.state.pop(key) for key in keys if key in self.state}
            self.record(legacy_network=legacy)
        self.foundation()

    def secret(self):
        return json.loads(self.client("secretsmanager").get_secret_value(SecretId=self.state["secret_arn"])["SecretString"])

    def alb_ready(self):
        value = self.client("elbv2").describe_load_balancers(LoadBalancerArns=[self.state["alb_arn"]])["LoadBalancers"][0]["State"]["Code"]
        return value == "active", value

    def distribution(self):
        s = self.state
        cf = self.client("cloudfront")
        def ready():
            status = cf.get_vpc_origin(Id=s["vpc_origin"])["VpcOrigin"]["Status"]
            return status == "Deployed", status
        wait("CloudFront VPC origin", ready, 1800)
        # Allow only the CloudFront service-managed security group at the private ALB.
        groups = self.client("ec2").describe_security_groups(Filters=[
            {"Name": "vpc-id", "Values": [s["vpc_id"]]},
            {"Name": "group-name", "Values": ["CloudFront-VPCOrigins-Service-SG"]}])["SecurityGroups"]
        if not groups:
            raise RuntimeError("CloudFront VPC origin security group not found")
        if not s.get("origin_sg_restricted"):
            self.client("ec2").authorize_security_group_ingress(GroupId=s["alb_sg"], IpPermissions=[{
                "IpProtocol": "tcp", "FromPort": 80, "ToPort": 80,
                "UserIdGroupPairs": [{"GroupId": groups[0]["GroupId"]}]}])
            self.client("ec2").revoke_security_group_ingress(GroupId=s["alb_sg"], IpPermissions=[{
                "IpProtocol": "tcp", "FromPort": 80, "ToPort": 80, "IpRanges": [{"CidrIp": s["vpc_cidr"]}]}])
            self.record(origin_sg_restricted=True)
        if not s.get("oac_id"):
            oac = cf.create_origin_access_control(OriginAccessControlConfig={
                "Name": NAME, "Description": "Private frontend bucket",
                "SigningProtocol": "sigv4", "SigningBehavior": "always",
                "OriginAccessControlOriginType": "s3"})["OriginAccessControl"]
            self.record(oac_id=oac["Id"])
        if not s.get("distribution_id"):
            caches = cf.list_cache_policies(Type="managed")["CachePolicyList"]["Items"]
            cache_ids = {p["CachePolicy"]["CachePolicyConfig"]["Name"]: p["CachePolicy"]["Id"] for p in caches}
            policies = cf.list_origin_request_policies(Type="managed")["OriginRequestPolicyList"]["Items"]
            request_ids = {p["OriginRequestPolicy"]["OriginRequestPolicyConfig"]["Name"]:
                           p["OriginRequestPolicy"]["Id"] for p in policies}
            config = {
                "CallerReference": NAME + "-" + str(time.time_ns()), "Comment": "Finance Box authenticated web demo",
                "Enabled": True, "DefaultRootObject": "index.html", "HttpVersion": "http2and3",
                "IsIPV6Enabled": True, "PriceClass": "PriceClass_100",
                "Origins": {"Quantity": 2, "Items": [
                    {"Id": "frontend", "DomainName": f"{s['bucket']}.s3.{self.region}.amazonaws.com",
                     "S3OriginConfig": {"OriginAccessIdentity": ""}, "OriginAccessControlId": s["oac_id"]},
                    {"Id": "api", "DomainName": s["alb_dns"],
                     "VpcOriginConfig": {"VpcOriginId": s["vpc_origin"], "OriginReadTimeout": 60, "OriginKeepaliveTimeout": 5},
                     "CustomHeaders": {"Quantity": 1, "Items": [{"HeaderName": "X-Origin-Verify",
                                                                 "HeaderValue": self.secret()["origin_key"]}]}}
                ]},
                "DefaultCacheBehavior": {"TargetOriginId": "frontend", "ViewerProtocolPolicy": "redirect-to-https",
                    "AllowedMethods": {"Quantity": 2, "Items": ["GET", "HEAD"]}, "Compress": True,
                    "CachePolicyId": cache_ids["Managed-CachingOptimized"], "TrustedSigners": {"Enabled": False, "Quantity": 0}},
                "CacheBehaviors": {"Quantity": 1, "Items": [{
                    "PathPattern": "/api/*", "TargetOriginId": "api", "ViewerProtocolPolicy": "https-only",
                    "AllowedMethods": {"Quantity": 7, "Items": ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"],
                                       "CachedMethods": {"Quantity": 2, "Items": ["GET", "HEAD"]}},
                    "CachePolicyId": cache_ids["Managed-CachingDisabled"],
                    "OriginRequestPolicyId": request_ids["Managed-AllViewerExceptHostHeader"],
                    "Compress": True, "TrustedSigners": {"Enabled": False, "Quantity": 0}
                }]},
                "ViewerCertificate": {"CloudFrontDefaultCertificate": True}
            }
            dist = cf.create_distribution_with_tags(DistributionConfigWithTags={
                "DistributionConfig": config, "Tags": {"Items": TAG_LIST}})["Distribution"]
            self.record(distribution_id=dist["Id"], distribution_arn=dist["ARN"],
                        domain=dist["DomainName"], url="https://" + dist["DomainName"])
        else:
            existing = cf.get_distribution_config(Id=s["distribution_id"])
            config = existing["DistributionConfig"]
            origin = next(item for item in config["Origins"]["Items"] if item["Id"] == "api")
            if origin["VpcOriginConfig"]["VpcOriginId"] != s["vpc_origin"]:
                origin["VpcOriginConfig"]["VpcOriginId"] = s["vpc_origin"]
                origin["DomainName"] = s["alb_dns"]
                cf.update_distribution(Id=s["distribution_id"], IfMatch=existing["ETag"],
                                       DistributionConfig=config)
        self.client("s3").put_bucket_policy(Bucket=s["bucket"], Policy=json.dumps({
            "Version": "2012-10-17", "Statement": [{"Sid": "CloudFrontOACOnly", "Effect": "Allow",
                "Principal": {"Service": "cloudfront.amazonaws.com"}, "Action": "s3:GetObject",
                "Resource": f"arn:aws:s3:::{s['bucket']}/*",
                "Condition": {"StringEquals": {"AWS:SourceArn": s["distribution_arn"]}}}]}))

    def role(self, name, policy):
        iam = self.client("iam")
        try:
            role = iam.get_role(RoleName=name)["Role"]
            if {v["Key"]: v["Value"] for v in role.get("Tags", [])}.get("Project") != TAGS["Project"]:
                raise ValueError("Refusing to modify an unowned role")
        except iam.exceptions.NoSuchEntityException:
            role = iam.create_role(RoleName=name, Tags=TAG_LIST, AssumeRolePolicyDocument=json.dumps({
                "Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": "ecs-tasks.amazonaws.com"},
                    "Action": "sts:AssumeRole", "Condition": {"StringEquals": {"aws:SourceAccount": self.state["account"]}}}]}))["Role"]
        iam.put_role_policy(RoleName=name, PolicyName=NAME, PolicyDocument=json.dumps({"Version": "2012-10-17", "Statement": policy}))
        return role["Arn"]

    def backend(self):
        s = self.state
        # Do this before publishing an image or modifying AWS resources. A stale
        # backend image must never advertise different policy contents.
        from build_policy_catalog import validate_bundle, DESTINATION
        policy = json.loads(DESTINATION.read_text())
        policy_deployment_file = ROOT / ".local/comparison-deployment.json"
        policy_deployment = json.loads(policy_deployment_file.read_text()) if policy_deployment_file.exists() else {}
        validate_bundle(policy, policy_deployment.get("imageUri"))
        packaged = json.loads(subprocess.check_output(
            ["docker", "run", "--rm", "--network", "none", "--read-only", "--entrypoint", "cat",
             NAME + ":latest", "/srv/policy_bundle.json"], text=True))
        if packaged != policy:
            raise ValueError("Backend image has a stale policy catalog; rebuild the backend image")
        gateway_file = ROOT / ".local/gateway-policy-deployment.json"
        gateway = json.loads(gateway_file.read_text()) if gateway_file.exists() else None
        if gateway:
            bundle_file = ROOT / "web/backend/gateway_policy_bundle.json"
            if hashlib.sha256(bundle_file.read_bytes()).hexdigest() != gateway.get("policy_bundle_sha256"):
                raise ValueError("AgentCore Policy bundle differs from verified deployment")
            versions = {key: gateway[key]["runtime_version"] for key in ("with_policy", "without_policy")}
            if gateway.get("verifiedVersions") != versions:
                raise RuntimeError("Verify both AgentCore Policy Runtime versions before deploying the backend")
            gateway_bundle = json.loads(bundle_file.read_text())
            packaged_gateway = json.loads(subprocess.check_output(
                ["docker", "run", "--rm", "--network", "none", "--read-only", "--entrypoint", "cat",
                 NAME + ":latest", "/srv/gateway_policy_bundle.json"], text=True))
            if packaged_gateway != gateway_bundle:
                raise ValueError("Backend image has a stale AgentCore Policy bundle")
        runtime = json.loads((ROOT / ".local/deployment.json").read_text())
        greenlight_file = ROOT / ".local/greenlight-deployment.json"
        greenlight = json.loads(greenlight_file.read_text()) if greenlight_file.exists() else None
        if greenlight and greenlight.get("verifiedVersions") != {
                target: greenlight.get(target, {}).get("runtime_version") for target in ("box", "agentcore")}:
            raise RuntimeError("Verify all Greenlight scenarios on both Runtime targets before deploying the backend")
        if greenlight:
            if greenlight.get("verifiedAuthorVersion") != greenlight.get("author", {}).get("runtime_version"):
                raise RuntimeError("Verify the official Greenlight author Runtime on all six workflows before deployment")
            expected = {file.name: hashlib.sha256(file.read_bytes()).hexdigest()
                        for file in (ROOT / "web/backend/greenlight").glob("*.py")}
            packaged = json.loads(subprocess.check_output(["docker", "run", "--rm", "--network", "none", "--read-only",
                "--entrypoint", "python", NAME + ":latest", "-c",
                "import pathlib,hashlib,json; print(json.dumps({p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in pathlib.Path('/srv/greenlight').glob('*.py')}))"], text=True))
            if packaged != expected:
                raise ValueError("Backend image has stale Greenlight code; rebuild before deployment")
        if (not runtime.get("workloadIdentityTemplateArn")
                or runtime.get("identityVerified") != runtime.get("runtimeVersion")):
            raise RuntimeError("Verify the IAM Runtime with tests/test_identity_cloud.py, then run scripts/deploy.py activate")
        log_group = "/ecs/" + NAME
        logs = self.client("logs")
        try:
            logs.create_log_group(logGroupName=log_group, tags=TAGS)
        except logs.exceptions.ResourceAlreadyExistsException:
            pass
        logs.put_retention_policy(logGroupName=log_group, retentionInDays=7)
        account, region = s["account"], self.region
        comparison_file = ROOT / ".local/comparison-deployment.json"
        comparison = json.loads(comparison_file.read_text()) if comparison_file.exists() else None
        runtime_arns = [runtime["runtimeArn"]]
        audit_groups = [runtime["auditLogGroup"]]
        if greenlight:
            runtime_arns.extend(greenlight[target]["runtime_arn"] for target in ("box", "agentcore"))
            if not greenlight.get("author", {}).get("runtime_arn"):
                raise ValueError("Deploy the official Greenlight generation Runtime first")
            runtime_arns.append(greenlight["author"]["runtime_arn"])
            audit_groups.append("aws/spans")
        if gateway:
            runtime_arns.extend(gateway[key]["runtime_arn"] for key in ("with_policy", "without_policy"))
            audit_groups.append("aws/spans")
        if comparison:
            versions = {key: comparison[key]["runtimeVersion"] for key in ("with_box", "without_box")}
            if comparison.get("verifiedVersions") != versions:
                raise RuntimeError("Verify both comparison Runtime versions before deploying the backend")
            runtime_arns.extend(comparison[key]["runtimeArn"] for key in ("with_box", "without_box"))
            audit_groups.append(comparison["auditLogGroup"])
        execution = self.role("FinanceBoxWebExecution", [
            {"Effect": "Allow", "Action": "ecr:GetAuthorizationToken", "Resource": "*"},
            {"Effect": "Allow", "Action": ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:BatchCheckLayerAvailability"],
             "Resource": s["repository_arn"]},
            {"Effect": "Allow", "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
             "Resource": f"arn:aws:logs:{region}:{account}:log-group:{log_group}:*"},
            {"Effect": "Allow", "Action": "secretsmanager:GetSecretValue", "Resource": s["secret_arn"]}
        ])
        task_permissions = [
            {"Effect": "Allow", "Action": ["bedrock-agentcore:InvokeAgentRuntime", "bedrock-agentcore:StopRuntimeSession"],
             "Resource": [resource for arn in runtime_arns for resource in (arn, arn + "/*")]},
            {"Effect": "Allow", "Action": ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem",
                                          "dynamodb:DeleteItem", "dynamodb:Query"], "Resource": s["table_arn"]},
            {"Effect": "Allow", "Action": "logs:FilterLogEvents",
             "Resource": [f"arn:aws:logs:{region}:{account}:log-group:{group}:*" for group in audit_groups]}
        ]
        if comparison and comparison.get("tradingMcp"):
            mcp_arn = comparison["tradingMcp"]["runtimeArn"]
            task_permissions.append({"Effect": "Allow", "Action": "bedrock-agentcore:StopRuntimeSession",
                                     "Resource": [mcp_arn, mcp_arn + "/*"]})
        if gateway:
            task_permissions.extend([
                {"Effect": "Allow", "Action": "lambda:InvokeFunction", "Resource": gateway["function_arn"]},
                {"Effect": "Allow", "Action": "xray:BatchGetTraces", "Resource": "*"},
            ])
        if greenlight:
            task_permissions.extend([
                {"Effect": "Allow", "Action": "lambda:InvokeFunction", "Resource": greenlight["function_arn"]},
                {"Effect": "Allow", "Action": "xray:BatchGetTraces", "Resource": "*"},
                {"Effect": "Allow", "Action": ["greenlight:AnalyzePolicies", "greenlight:CheckAction"], "Resource": "*"},
                {"Effect": "Allow", "Action": ["bedrock-agentcore:ListPolicies", "bedrock-agentcore:GetPolicy",
                    "bedrock-agentcore:CreatePolicy", "bedrock-agentcore:DeletePolicy", "bedrock-agentcore:ListTagsForResource"],
                 "Resource": [greenlight["policy_engine_arn"], greenlight["policy_engine_arn"] + "/policy/*", greenlight["gateway_arn"]]},
                {"Effect": "Allow", "Action": ["bedrock-agentcore:GetGateway", "bedrock-agentcore:ManageResourceScopedPolicy",
                    "bedrock-agentcore:InvokeGateway", "bedrock-agentcore:ListGatewayTargets", "bedrock-agentcore:GetGatewayTarget"],
                 "Resource": greenlight["gateway_arn"]},
            ])
        task = self.role("FinanceBoxWebTask", task_permissions)
        tag = "web-" + str(time.time_ns())
        image = s["repository"] + ":" + tag
        subprocess.run(["docker", "tag", NAME + ":latest", image], check=True)
        auth = self.client("ecr").get_authorization_token()["authorizationData"][0]
        user, password = base64.b64decode(auth["authorizationToken"]).decode().split(":", 1)
        with tempfile.TemporaryDirectory(prefix="finance-web-ecr-") as directory:
            login = subprocess.run(["docker", "--config", directory, "login", "--username", user, "--password-stdin",
                                    auth["proxyEndpoint"]], input=password, text=True, capture_output=True)
            if login.returncode:
                raise RuntimeError("ECR login failed")
            subprocess.run(["docker", "--config", directory, "push", image], check=True)
        digest = self.client("ecr").describe_images(repositoryName=NAME, imageIds=[{"imageTag": tag}])["imageDetails"][0]["imageDigest"]
        ecs = self.client("ecs")
        if not s.get("cluster"):
            cluster = ecs.create_cluster(clusterName=NAME, tags=[{"key": k, "value": v} for k, v in TAGS.items()])["cluster"]
            self.record(cluster=cluster["clusterArn"])
        env = {"AWS_REGION": region, "USER_POOL": s["user_pool"], "CLIENT_ID": s["client_id"], "TABLE_NAME": s["table"],
               "PUBLIC_ORIGIN": s["url"], "RUNTIME_ARN": runtime["runtimeArn"], "AUDIT_LOG_GROUP": runtime["auditLogGroup"],
               "AUDIT_LOG_STREAM": runtime["auditLogStream"]}
        if comparison and comparison.get("tradingMcp"):
            env["TRADING_MCP_ARN"] = comparison["tradingMcp"]["runtimeArn"]
        if comparison:
            env.update(COMPARE_WITH_BOX_ARN=comparison["with_box"]["runtimeArn"],
                COMPARE_WITHOUT_BOX_ARN=comparison["without_box"]["runtimeArn"],
                COMPARE_AUDIT_LOG_GROUP=comparison["auditLogGroup"],
                COMPARE_IMAGE_URI=comparison["imageUri"], COMPARE_ROLE_ARN=comparison["roleArn"])
        if gateway:
            config = {key: gateway[key] for key in ("region", "policy_engine_arn", "function_arn", "image_uri")}
            for side in ("with_policy", "without_policy"):
                config[side] = {key: gateway[side][key] for key in (
                    "runtime_arn", "runtime_version", "role_arn", "gateway_id", "gateway_arn", "gateway_url")}
            env["GATEWAY_POLICY_DEPLOYMENT"] = json.dumps(config, separators=(",", ":"))
        if greenlight:
            config = {key: greenlight[key] for key in ("region", "policy_engine_id", "policy_engine_arn", "gateway_id",
                "gateway_arn", "gateway_url", "function_arn", "image_uri")}
            for target in ("box", "agentcore"):
                config[target] = {key: greenlight[target][key] for key in ("runtime_arn", "runtime_version")}
            config["author"] = {key: greenlight["author"][key] for key in ("runtime_arn", "runtime_version")}
            env["GREENLIGHT_DEPLOYMENT"] = json.dumps(config, separators=(",", ":"))
        definition = ecs.register_task_definition(family=NAME, networkMode="awsvpc",
            requiresCompatibilities=["FARGATE"], cpu="512", memory="1024", executionRoleArn=execution, taskRoleArn=task,
            runtimePlatform={"cpuArchitecture": "ARM64", "operatingSystemFamily": "LINUX"},
            containerDefinitions=[{"name": "api", "image": s["repository"] + "@" + digest, "essential": True,
                "portMappings": [{"containerPort": 8000, "protocol": "tcp"}],
                "environment": [{"name": k, "value": v} for k, v in env.items()],
                "secrets": [{"name": "ORIGIN_KEY", "valueFrom": s["secret_arn"] + ":origin_key::"}],
                "logConfiguration": {"logDriver": "awslogs", "options": {"awslogs-group": log_group,
                                      "awslogs-region": region, "awslogs-stream-prefix": "api"}},
                "linuxParameters": {"initProcessEnabled": True}, "readonlyRootFilesystem": True,
                "user": "10001", "stopTimeout": 120}],
            tags=[{"key": k, "value": v} for k, v in TAGS.items()])["taskDefinition"]["taskDefinitionArn"]
        self.record(task_definition=definition, backend_image=s["repository"] + "@" + digest)
        existing = ecs.describe_services(cluster=s["cluster"], services=[NAME]).get("services", [])
        if existing and existing[0]["status"] != "INACTIVE":
            ecs.update_service(cluster=s["cluster"], service=NAME, taskDefinition=definition, desiredCount=1,
                networkConfiguration={"awsvpcConfiguration": {"subnets": s["subnets"], "securityGroups": [s["task_sg"]],
                                                               "assignPublicIp": "ENABLED"}},
                loadBalancers=[{"targetGroupArn": s["target_group"], "containerName": "api", "containerPort": 8000}])
        else:
            ecs.create_service(cluster=s["cluster"], serviceName=NAME, taskDefinition=definition, desiredCount=1,
                launchType="FARGATE", platformVersion="LATEST",
                networkConfiguration={"awsvpcConfiguration": {"subnets": s["subnets"], "securityGroups": [s["task_sg"]],
                                                               "assignPublicIp": "ENABLED"}},
                loadBalancers=[{"targetGroupArn": s["target_group"], "containerName": "api", "containerPort": 8000}],
                healthCheckGracePeriodSeconds=60, enableECSManagedTags=True,
                deploymentConfiguration={"minimumHealthyPercent": 0, "maximumPercent": 200,
                                         "deploymentCircuitBreaker": {"enable": True, "rollback": True}},
                tags=[{"key": k, "value": v} for k, v in TAGS.items()])
        self.record(service=NAME)

    def frontend(self):
        folder = ROOT / "web/frontend/dist"
        if not (folder / "index.html").exists():
            raise ValueError("Build web/frontend first")
        for path in folder.rglob("*"):
            if path.is_file():
                key = path.relative_to(folder).as_posix()
                self.client("s3").put_object(Bucket=self.state["bucket"], Key=key, Body=path.read_bytes(),
                    ContentType=mimetypes.guess_type(key)[0] or "application/octet-stream",
                    CacheControl="no-cache" if key == "index.html" else "public,max-age=31536000,immutable")
        self.client("cloudfront").create_invalidation(DistributionId=self.state["distribution_id"],
            InvalidationBatch={"Paths": {"Quantity": 1, "Items": ["/*"]}, "CallerReference": str(time.time_ns())})

    def status(self):
        s = self.state
        def healthy():
            states = self.client("elbv2").describe_target_health(TargetGroupArn=s["target_group"])["TargetHealthDescriptions"]
            healthy = any(t["TargetHealth"]["State"] == "healthy" for t in states)
            return healthy, ",".join(t["TargetHealth"]["State"] for t in states) or "waiting for ECS task"
        wait("ECS backend", healthy, 900)
        def deployed():
            status = self.client("cloudfront").get_distribution(Id=s["distribution_id"])["Distribution"]["Status"]
            return status == "Deployed", status
        wait("CloudFront distribution", deployed, 1800)
        print(json.dumps({"url": s["url"], "username": "demo", "credentials_secret": NAME + "/credentials",
                          "login_file": str(ROOT / ".local/web-login.json")}, indent=2), flush=True)

    def cleanup_legacy(self):
        """Remove only this deployment's superseded origins, never the shared VPC."""
        old = self.state.get("legacy_network")
        if not old or old.get("cleaned"):
            return
        cf, elb, ec2 = self.client("cloudfront"), self.client("elbv2"), self.client("ec2")
        distribution = cf.get_distribution(Id=self.state["distribution_id"])["Distribution"]
        if distribution["Status"] != "Deployed":
            raise RuntimeError("Wait for the replacement CloudFront origin to deploy before cleanup")
        for origin in distribution["DistributionConfig"]["Origins"]["Items"]:
            if origin.get("VpcOriginConfig", {}).get("VpcOriginId") == old["vpc_origin"]:
                raise RuntimeError("Old origin is still referenced")
        try:
            origin = cf.get_vpc_origin(Id=old["vpc_origin"])
            if origin["VpcOrigin"]["Status"] == "Deployed":
                cf.delete_vpc_origin(Id=old["vpc_origin"], IfMatch=origin["ETag"])
        except ClientError as error:
            if error.response["Error"]["Code"] not in ("EntityNotFound", "NoSuchResource", "NoSuchVpcOrigin"):
                raise

        def origin_deleted():
            try:
                value = cf.get_vpc_origin(Id=old["vpc_origin"])
                return False, value["VpcOrigin"]["Status"]
            except ClientError as error:
                if error.response["Error"]["Code"] in ("EntityNotFound", "NoSuchResource", "NoSuchVpcOrigin"):
                    return True, "deleted"
                raise
        try:
            tags = elb.describe_tags(ResourceArns=[old["alb_arn"]])["TagDescriptions"][0]["Tags"]
            if {t["Key"]: t["Value"] for t in tags}.get("Project") != TAGS["Project"]:
                raise ValueError("Refusing to delete an unowned load balancer")
            try:
                elb.delete_load_balancer(LoadBalancerArn=old["alb_arn"])
            except ClientError as error:
                if error.response["Error"]["Code"] != "ResourceInUse":
                    raise
                wait("Superseded VPC origin", origin_deleted, 1800)
                elb.delete_load_balancer(LoadBalancerArn=old["alb_arn"])
            elb.get_waiter("load_balancers_deleted").wait(LoadBalancerArns=[old["alb_arn"]])
        except elb.exceptions.LoadBalancerNotFoundException:
            pass
        def delete_target_group():
            try:
                elb.delete_target_group(TargetGroupArn=old["target_group"])
                return True, "deleted"
            except elb.exceptions.TargetGroupNotFoundException:
                return True, "deleted"
            except ClientError as error:
                if error.response["Error"]["Code"] == "ResourceInUse":
                    return False, "waiting for listener removal"
                raise
        wait("Superseded target group", delete_target_group, 600)
        for key in ("task_sg", "alb_sg"):
            def delete_group():
                try:
                    group = ec2.describe_security_groups(GroupIds=[old[key]])["SecurityGroups"][0]
                    if {t["Key"]: t["Value"] for t in group.get("Tags", [])}.get("Project") != TAGS["Project"]:
                        raise ValueError("Refusing to delete an unowned security group")
                    ec2.delete_security_group(GroupId=old[key])
                    return True, "deleted"
                except ClientError as error:
                    code = error.response["Error"]["Code"]
                    if code == "InvalidGroup.NotFound":
                        return True, "deleted"
                    if code == "DependencyViolation":
                        return False, "waiting for released network interfaces"
                    raise
            wait("Superseded " + key, delete_group, 600)
        wait("Superseded VPC origin", origin_deleted, 1800)
        self.record(legacy_network={**old, "cleaned": True})
        print("Superseded demo resources removed; shared VPC and other projects untouched.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("foundation", "isolate_network", "cleanup_legacy", "distribution", "backend", "frontend", "status", "deploy"))
    parser.add_argument("--region", default="us-east-1")
    args = parser.parse_args()
    deployment = Deployment(args.region)
    if args.command == "deploy":
        for step in ("foundation", "distribution", "backend", "frontend", "status"):
            getattr(deployment, step)()
    else:
        getattr(deployment, args.command)()
