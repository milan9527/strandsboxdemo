"""IAM for agents resources and fail-closed resource policies (direct AWS APIs)."""
import json
import time

PROVIDER = "finance-box"
TEMPLATE = "finance-box-runtime"
RUNTIME_NAME = "FinanceBoxIdentity"


def provision_identity(aws, desired, state):
    iam = aws["iam"]
    account, region = desired["account"], desired["region"]
    tags = [{"Key": "Project", "Value": "FinanceBoxDemo"},
            {"Key": "ManagedBy", "Value": "finance-box-direct-api"}]
    provider_arn = f"arn:aws:iam::{account}:workload-identity-provider/{PROVIDER}"
    template_arn = f"arn:aws:iam::{account}:workload-identity-template/{TEMPLATE}"
    try:
        provider = iam.get_workload_identity_provider(WorkloadIdentityProviderArn=provider_arn)
    except iam.exceptions.NoSuchEntityException:
        provider = iam.create_workload_identity_provider(
            ProviderName=PROVIDER, ResourceScope="ACCOUNT", Scheme="SPIFFE",
            WorkloadIdentityDomain=f"finance-box.{account}.aws.internal", Tags=tags)
    _owned(provider, tags)
    try:
        template = iam.get_workload_identity_template(WorkloadIdentityTemplateArn=template_arn)
    except iam.exceptions.NoSuchEntityException:
        template = iam.create_workload_identity_template(
            Name=TEMPLATE, ResourceScope="ACCOUNT", WorkloadIdentityProviderArn=provider_arn,
            PathPattern="{aws:RequestedRegion}/bedrock-agentcore/runtime/"
                        "{aws:WorkloadAttestation/aws/bedrock-agentcore/RuntimeName}/"
                        "{aws:WorkloadAttestation/aws/bedrock-agentcore/RuntimeId}",
            AttestationPolicy=json.dumps({
                "Version": "2012-10-17", "Statement": [{
                    "Effect": "Allow", "Principal": {"Service": "bedrock-agentcore.amazonaws.com"},
                    "Action": "sts:IssueWorkloadIdentityContext",
                    "Condition": {"StringEquals": {"aws:SourceAccount": account}}}]}),
            Tags=tags)
    _owned(template, tags)
    state.update(identityProviderArn=provider_arn, workloadIdentityTemplateArn=template_arn,
                 identityBucket=f"finance-box-identity-{account}-{region}",
                 identitySubjectPrefix=f"spiffe://finance-box.{account}.aws.internal/{region}/bedrock-agentcore/runtime/{RUNTIME_NAME}/")


def _owned(resource, tags):
    actual = {t["Key"]: t["Value"] for t in resource.get("Tags", [])}
    if any(actual.get(t["Key"]) != t["Value"] for t in tags):
        raise RuntimeError("Identity resource is not owned by this project")


def subject(state):
    return state["identitySubjectPrefix"] + state.get("runtimeId", RUNTIME_NAME + "-*")


def identity_conditions(state):
    return {"StringLike": {"aws:OriginIdentity/Subject": subject(state)},
            "StringEquals": {"aws:OriginIdentity/Issuer": state["identityProviderArn"]}}


def deny_without_identity(state, actions, resources, principal=None):
    result = []
    for suffix, operator, key, value in [
        ("Subject", "StringNotLike", "aws:OriginIdentity/Subject", subject(state)),
        ("Issuer", "StringNotEquals", "aws:OriginIdentity/Issuer", state["identityProviderArn"]),
    ]:
        statement = {"Sid": "DenyMissingOrWrong" + suffix, "Effect": "Deny", "Action": actions,
                     "Resource": resources, "Condition": {operator: {key: value}}}
        if principal:
            statement["Principal"] = {"AWS": principal}
        result.append(statement)
    return result


def secure_role(iam, state):
    """Both Bedrock calls and S3 identity proof require the attested identity."""
    actions = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
    bucket = state["identityBucket"]
    policy = {"Version": "2012-10-17", "Statement": [
        {"Sid": "ReadIdentityProbe", "Effect": "Allow", "Action": "s3:GetObject",
         "Resource": f"arn:aws:s3:::{bucket}/*",
         "Condition": identity_conditions(state)},
        *deny_without_identity(state, actions, "*"),
    ]}
    iam.put_role_policy(RoleName=state["roleArn"].split("/")[-1],
                        PolicyName="FinanceAgentIdentityRequired", PolicyDocument=json.dumps(policy))


def provision_probe(s3, state):
    """A private, synthetic document protected by agent identity, plus a deny control."""
    bucket, region = state["identityBucket"], state["region"]
    try:
        s3.head_bucket(Bucket=bucket, ExpectedBucketOwner=state["account"])
        tags = s3.get_bucket_tagging(Bucket=bucket)["TagSet"]
        if {"Key": "Project", "Value": "FinanceBoxDemo"} not in tags:
            raise RuntimeError("Probe bucket is not owned by this project")
    except s3.exceptions.ClientError as e:
        if e.response["Error"]["Code"] not in ("404", "NoSuchBucket"):
            raise
        kwargs = {} if region == "us-east-1" else {"CreateBucketConfiguration": {"LocationConstraint": region}}
        s3.create_bucket(Bucket=bucket, **kwargs)
        s3.put_bucket_tagging(Bucket=bucket, Tagging={"TagSet": [{"Key": "Project", "Value": "FinanceBoxDemo"}]})
    s3.put_public_access_block(Bucket=bucket, PublicAccessBlockConfiguration={
        "BlockPublicAcls": True, "IgnorePublicAcls": True, "BlockPublicPolicy": True, "RestrictPublicBuckets": True})
    s3.put_bucket_encryption(Bucket=bucket, ServerSideEncryptionConfiguration={
        "Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}]})
    for key in ("trading-policy.json", "other-agent.json"):
        s3.put_object(Bucket=bucket, Key=key, ContentType="application/json",
                      Body=json.dumps({"simulated": True, "policy": "paper-trading-only", "version": 1,
                                       "expected_subject": subject(state), "issuer": state["identityProviderArn"]}).encode())
    principal = state["roleArn"]
    statements = [
        {"Sid": "AllowTradingAgent", "Effect": "Allow", "Principal": {"AWS": principal},
         "Action": "s3:GetObject", "Resource": f"arn:aws:s3:::{bucket}/trading-policy.json",
         "Condition": identity_conditions(state)},
        *deny_without_identity(state, "s3:GetObject", f"arn:aws:s3:::{bucket}/*", principal),
        {"Sid": "OtherAgentOnly", "Effect": "Deny", "Principal": {"AWS": principal},
         "Action": "s3:GetObject", "Resource": f"arn:aws:s3:::{bucket}/other-agent.json",
         "Condition": {"StringNotEquals": {"aws:OriginIdentity/Subject": "spiffe://other-agent.invalid/agent"}}},
        {"Sid": "TLSOnly", "Effect": "Deny", "Principal": "*", "Action": "s3:*",
         "Resource": [f"arn:aws:s3:::{bucket}", f"arn:aws:s3:::{bucket}/*"],
         "Condition": {"Bool": {"aws:SecureTransport": "false"}}},
    ]
    for attempt in range(6):
        try:
            s3.put_bucket_policy(Bucket=bucket, Policy=json.dumps({"Version": "2012-10-17", "Statement": statements}))
            break
        except s3.exceptions.ClientError as error:
            if (attempt == 5 or error.response["Error"]["Code"] != "MalformedPolicy"
                    or "Invalid principal" not in error.response["Error"]["Message"]):
                raise
            time.sleep(3)  # A new role can take a moment to propagate to S3.
