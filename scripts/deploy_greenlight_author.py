#!/usr/bin/env python3
"""Deploy the official Greenlight plugin worker with a generation-only IAM role."""
import base64
import json
import subprocess
import tempfile
import time
from deploy_greenlight import Deployment, ROOT, TAGS, owned, save, wait


def deploy():
    deployment = Deployment('us-east-1')
    s, aws, control = deployment.state, deployment.aws, deployment.control
    name = 'FinanceGreenlightAuthor'
    repository = 'finance-greenlight-author'
    bucket = f'finance-greenlight-author-{deployment.account}-{deployment.region}'
    storage = aws.client('s3')
    try:
        storage.head_bucket(Bucket=bucket, ExpectedBucketOwner=deployment.account)
        owned({row['Key']: row['Value'] for row in storage.get_bucket_tagging(Bucket=bucket)['TagSet']})
    except storage.exceptions.ClientError as error:
        if error.response['Error']['Code'] not in ('404', 'NoSuchBucket'):
            raise
        storage.create_bucket(Bucket=bucket)
        storage.put_bucket_tagging(Bucket=bucket, Tagging={'TagSet': [{'Key': k, 'Value': v} for k, v in TAGS.items()]})
    storage.put_public_access_block(Bucket=bucket, PublicAccessBlockConfiguration={k: True for k in
        ['BlockPublicAcls', 'IgnorePublicAcls', 'BlockPublicPolicy', 'RestrictPublicBuckets']})
    storage.put_bucket_lifecycle_configuration(Bucket=bucket, LifecycleConfiguration={'Rules': [
        {'ID': 'expire-authoring', 'Status': 'Enabled', 'Filter': {'Prefix': 'greenlight/'}, 'Expiration': {'Days': 7}}]})
    ecr = aws.client('ecr')
    try:
        repo = ecr.describe_repositories(repositoryNames=[repository])['repositories'][0]
        owned({row['Key']: row['Value'] for row in ecr.list_tags_for_resource(resourceArn=repo['repositoryArn'])['tags']})
    except ecr.exceptions.RepositoryNotFoundException:
        repo = ecr.create_repository(repositoryName=repository, imageTagMutability='IMMUTABLE',
            imageScanningConfiguration={'scanOnPush': True}, tags=[{'Key': k, 'Value': v} for k, v in TAGS.items()])['repository']
    tag = 'author-' + str(time.time_ns())
    image = repo['repositoryUri'] + ':' + tag
    subprocess.run(['docker', 'tag', repository + ':latest', image], check=True)
    auth = ecr.get_authorization_token()['authorizationData'][0]
    username, password = base64.b64decode(auth['authorizationToken']).decode().split(':', 1)
    with tempfile.TemporaryDirectory(dir=ROOT / '.local', prefix='author-ecr-') as directory:
        login = subprocess.run(['docker', '--config', directory, 'login', '--username', username,
            '--password-stdin', auth['proxyEndpoint']], input=password, text=True, capture_output=True)
        if login.returncode:
            raise RuntimeError('ECR login failed')
        subprocess.run(['docker', '--config', directory, 'push', image], check=True)
    digest = ecr.describe_images(repositoryName=repository, imageIds=[{'imageTag': tag}])['imageDetails'][0]['imageDigest']
    image = repo['repositoryUri'] + '@' + digest
    statements = [
        {'Effect': 'Allow', 'Action': ['ecr:BatchGetImage', 'ecr:GetDownloadUrlForLayer', 'ecr:BatchCheckLayerAvailability'], 'Resource': repo['repositoryArn']},
        {'Effect': 'Allow', 'Action': 'ecr:GetAuthorizationToken', 'Resource': '*'},
        {'Effect': 'Allow', 'Action': ['bedrock:InvokeModel', 'bedrock:InvokeModelWithResponseStream'], 'Resource': s['model_resources']},
        {'Effect': 'Allow', 'Action': ['greenlight:AnalyzePolicies', 'greenlight:CheckAction', 'greenlight:SimulatePolicies'], 'Resource': '*'},
        {'Effect': 'Allow', 'Action': ['s3:GetBucketLocation'], 'Resource': f'arn:aws:s3:::{bucket}'},
        {'Effect': 'Allow', 'Action': ['s3:ListBucket'], 'Resource': f'arn:aws:s3:::{bucket}', 'Condition': {'StringLike': {'s3:prefix': ['greenlight/*']}}},
        {'Effect': 'Allow', 'Action': ['s3:GetObject', 's3:PutObject'], 'Resource': f'arn:aws:s3:::{bucket}/greenlight/*'},
        {'Effect': 'Allow', 'Action': ['logs:CreateLogGroup', 'logs:CreateLogStream', 'logs:PutLogEvents', 'logs:DescribeLogStreams'],
         'Resource': f'arn:aws:logs:{deployment.region}:{deployment.account}:log-group:/aws/bedrock-agentcore/runtimes/{name}*'},
    ]
    role = deployment.role(name, 'bedrock-agentcore.amazonaws.com', statements)
    row = s.setdefault('author', {})
    request = dict(agentRuntimeArtifact={'containerConfiguration': {'containerUri': image}}, roleArn=role,
        networkConfiguration={'networkMode': 'PUBLIC'}, protocolConfiguration={'serverProtocol': 'HTTP'}, platformVersion='V2',
        lifecycleConfiguration={'idleRuntimeSessionTimeout': 300, 'maxLifetime': 3600},
        environmentVariables={'AWS_REGION': deployment.region, 'GREENLIGHT_RESULTS_BUCKET': bucket},
        description='Unmodified AWS Greenlight plugin authoring; no policy deployment privileges')
    if row.get('runtime_id'):
        owned(control.list_tags_for_resource(resourceArn=row['runtime_arn'])['tags'])
        result = control.update_agent_runtime(agentRuntimeId=row['runtime_id'], **request)
    else:
        for attempt in range(12):
            try:
                result = control.create_agent_runtime(agentRuntimeName=name, tags=TAGS, **request)
                break
            except Exception as error:
                if attempt == 11 or 'role' not in str(error).lower():
                    raise
                time.sleep(5)
    row.update(runtime_id=result['agentRuntimeId'], runtime_arn=result['agentRuntimeArn'],
        runtime_version=result['agentRuntimeVersion'], role_arn=role, image_uri=image, results_bucket=bucket,
        toolkit_version='0.2.2')
    save(s)
    wait(lambda: control.get_agent_runtime(agentRuntimeId=row['runtime_id']))
    print(json.dumps({'author': row}, indent=2))


if __name__ == '__main__':
    deploy()
