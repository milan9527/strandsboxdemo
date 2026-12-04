#!/usr/bin/env python3
"""Validate outbound AWS access using a disposable task with the real ECS task role."""
import json
from pathlib import Path
import time

import boto3

ROOT = Path(__file__).resolve().parents[2]
CODE = r'''
import json,os,time,uuid,urllib.request
import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from jobs import execute_run
region=os.environ["AWS_REGION"]
timeouts=Config(connect_timeout=5,read_timeout=10,retries={"max_attempts":0})
c=boto3.client("cognito-idp",region_name=region,config=timeouts)
try:
    c.initiate_auth(ClientId=os.environ["CLIENT_ID"],AuthFlow="USER_PASSWORD_AUTH",
                   AuthParameters={"USERNAME":"connectivity-test-missing-user","PASSWORD":"incorrect-test-password"})
except ClientError as error:
    assert error.response["Error"]["Code"] == "NotAuthorizedException", error.response["Error"]["Code"]
else:
    raise AssertionError("Unexpected authentication")
issuer=f"https://cognito-idp.{region}.amazonaws.com/{os.environ['USER_POOL']}"
assert json.load(urllib.request.urlopen(issuer+"/.well-known/jwks.json",timeout=10))["keys"]
boto3.client("dynamodb",region_name=region,config=timeouts).get_item(
    TableName=os.environ["TABLE_NAME"],Key={"pk":{"S":"CONNECTIVITY#TEST"},"sk":{"S":"META"}})
run={"id":f"{int(time.time()*1000)}-{uuid.uuid4().hex[:16]}","owner":"ecs-network-check",
     "scenario":"bypass","steps":[],"narrative":"","tokens":{"input":0,"output":0},
     "model_calls":0,"ledger":{"cash_cents":1000000},"audit":[],"checks":[]}
class Store:
    def save_run(self,run): pass
    def unlock(self,*args): pass
execute_run(run,Store())
assert run["status"] == "complete" and run["audit_status"] == "verified", run.get("error",run["status"])
assert run["session_stopped"] and run["ledger"]["cash_cents"] == 1000000
print(json.dumps({"status":"PASS","checks":["Cognito API","Cognito JWKS","DynamoDB",
      "InvokeAgentRuntime","Box denial","CloudWatch audit","StopRuntimeSession"],
      "audit_records":len(run["audit"]),"duration_seconds":run["duration_seconds"]}),flush=True)
'''


def main():
    state = json.loads((ROOT / ".local/web-deployment.json").read_text())
    ecs = boto3.client("ecs", region_name=state["region"])
    result = ecs.run_task(cluster=state["cluster"], taskDefinition=state["task_definition"],
        count=1, launchType="FARGATE", platformVersion="LATEST", startedBy="finance-box-web-test",
        networkConfiguration={"awsvpcConfiguration": {"subnets": [state["subnets"][0]],
            "securityGroups": [state["task_sg"]], "assignPublicIp": "ENABLED"}},
        overrides={"containerOverrides": [{"name": "api", "command": ["python", "-c", CODE]}]})
    assert not result.get("failures"), result.get("failures")
    arn = result["tasks"][0]["taskArn"]
    print("Disposable ECS validation task started", flush=True)
    deadline = time.monotonic() + 240
    last = None
    task = {}
    try:
        while time.monotonic() < deadline:
            task = ecs.describe_tasks(cluster=state["cluster"], tasks=[arn])["tasks"][0]
            status = task["lastStatus"]
            if status != last:
                print("ECS validation:", status, flush=True)
                last = status
            if status == "STOPPED":
                break
            time.sleep(5)
        else:
            raise TimeoutError("ECS validation timed out")
        logs = boto3.client("logs", region_name=state["region"])
        events = logs.get_log_events(logGroupName="/ecs/finance-box-web",
            logStreamName="api/api/" + arn.rsplit("/", 1)[-1], startFromHead=True)["events"]
        for event in events:
            print(event["message"], flush=True)
        assert task["containers"][0].get("exitCode") == 0, task.get("stoppedReason")
        report = next(json.loads(e["message"]) for e in events if e["message"].startswith('{"status": "PASS"'))
        directory = ROOT / ".local/web-test"
        directory.mkdir(exist_ok=True)
        (directory / "ecs-connectivity.json").write_text(json.dumps(report, indent=2) + "\n")
    finally:
        if task.get("lastStatus") != "STOPPED":
            ecs.stop_task(cluster=state["cluster"], task=arn, reason="Disposable demo validation finished")


if __name__ == "__main__":
    main()
