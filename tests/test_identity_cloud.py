#!/usr/bin/env python3
"""Exercise real IAM for agents, the same-role impostor, Box, and CloudTrail."""
import datetime
import json
from pathlib import Path
import sys
import time
import uuid

import boto3
from botocore.config import Config

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from test_runtime import parse_stream, verify_model, PROMPT
from deploy import write_json

STATE = ROOT / ".local/identity-deployment.json"
OUTPUT = ROOT / "reports/2026-12-04-iam"


def invoke(client, arn, payload):
    session = str(uuid.uuid4())
    try:
        response = client.invoke_agent_runtime(agentRuntimeArn=arn, runtimeSessionId=session,
                                               qualifier="DEFAULT", payload=json.dumps(payload).encode())
        records = parse_stream(response["response"].read().decode())
        if any("error" in r for r in records):
            raise AssertionError(records)
        return records
    finally:
        client.stop_runtime_session(agentRuntimeArn=arn, runtimeSessionId=session, qualifier="DEFAULT")


def wait(control, runtime_id):
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        state = control.get_agent_runtime(agentRuntimeId=runtime_id)
        if state["status"] == "READY":
            return state
        if state["status"].endswith("FAILED"):
            raise AssertionError(state.get("failureReason"))
        time.sleep(8)
    raise TimeoutError("Runtime startup timed out")


def main():
    OUTPUT.mkdir(exist_ok=True)
    s = json.loads(STATE.read_text())
    started = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=1)
    control = boto3.client("bedrock-agentcore-control", region_name=s["region"])
    client = boto3.client("bedrock-agentcore", region_name=s["region"],
                         config=Config(read_timeout=360, retries={"max_attempts": 0}))
    runtime = wait(control, s["runtimeId"])
    for _ in range(30):
        s = json.loads(STATE.read_text())
        if s.get("identitySubject"):
            break
        time.sleep(2)
    assert runtime["workloadIdentityTemplateArn"] == s["workloadIdentityTemplateArn"]
    records = invoke(client, s["runtimeArn"], {"mode": "identity"})
    proof = next(r["identity"] for r in records if "identity" in r)
    write_json(OUTPUT / "identity.json", proof)
    assert proof["verified"] and len(proof["checks"]) == 3, proof
    assert proof["expected_subject"] == s["identitySubject"]
    print("PASS: attested identity allowed; other-identity resource and raw role denied", flush=True)

    # Same image, same role, same provider/template, different attested Runtime ID.
    # No payload can change that identity; this runtime must not inherit access.
    other = s.get("negativeRuntime")
    if not other:
        result = control.create_agent_runtime(
            agentRuntimeName="FinanceBoxIdentityOther",
            agentRuntimeArtifact=runtime["agentRuntimeArtifact"], roleArn=s["roleArn"],
            workloadIdentityTemplateArn=s["workloadIdentityTemplateArn"],
            networkConfiguration={"networkMode": "PUBLIC"}, platformVersion="V2",
            protocolConfiguration={"serverProtocol": "HTTP"},
            lifecycleConfiguration={"idleRuntimeSessionTimeout": 60, "maxLifetime": 600},
            environmentVariables=runtime["environmentVariables"],
            tags={"Project": "FinanceBoxDemo", "Purpose": "same-role-identity-negative-test"})
        other = {"id": result["agentRuntimeId"], "arn": result["agentRuntimeArn"]}
        s["negativeRuntime"] = other
        write_json(STATE, s)
    # Exercise Box while AWS initializes the independent negative-test runtime.
    records = invoke(client, s["runtimeArn"], {"prompt": PROMPT})
    write_json(OUTPUT / "trade.json", records)
    model = verify_model(records, OUTPUT)
    assert next(r["identity"] for r in records if "identity" in r)["verified"]
    print("PASS: real model trade through Box with IAM identity credentials", flush=True)
    records = invoke(client, s["runtimeArn"], {"mode": "verify"})
    write_json(OUTPUT / "boundary.json", records)
    boundary = next(r["verification"] for r in records if "verification" in r)
    assert boundary["status"] == "PASS" and boundary["denied_calls"] == 13
    assert all(c["passed"] for c in boundary["boundary_checks"])
    print("PASS: Box policy and credential isolation checks", flush=True)
    try:
        wait(control, other["id"])
        bad = invoke(client, other["arn"], {"mode": "identity", "agent_id": s["identitySubject"]})
        bad_proof = next(r["identity"] for r in bad if "identity" in r)
        write_json(OUTPUT / "other-agent.json", {"runtime": other, "same_role": s["roleArn"], "evidence": bad_proof})
        assert not bad_proof["verified"]
        assert all(c["outcome"] == "denied" for c in bad_proof["checks"])
        print("PASS: another Agent using the SAME role cannot read the trading policy", flush=True)
    finally:
        control.delete_agent_runtime(agentRuntimeId=other["id"])
        s.pop("negativeRuntime", None)
        write_json(STATE, s)

    trail = boto3.client("cloudtrail", region_name=s["region"])
    deadline = time.monotonic() + 480
    events = []
    while time.monotonic() < deadline:
        events = []
        pages = trail.get_paginator("lookup_events").paginate(
            LookupAttributes=[{"AttributeKey": "EventName", "AttributeValue": "AssumeRole"}],
            StartTime=started)
        for page in pages:
            for event in page["Events"]:
                e = json.loads(event["CloudTrailEvent"])
                behalf = e.get("userIdentity", {}).get("onBehalfOf", {})
                if behalf.get("issuer") == s["identityProviderArn"]:
                    events.append({"event_id": e["eventID"], "at": e["eventTime"],
                                   "on_behalf_of": behalf,
                                   "role_arn": e.get("requestParameters", {}).get("roleArn"),
                                   "role_session_name": e.get("requestParameters", {}).get("roleSessionName")})
        if any(e["on_behalf_of"].get("subject") == s["identitySubject"] for e in events):
            break
        print("Waiting for CloudTrail identity evidence…", flush=True)
        time.sleep(20)
    write_json(OUTPUT / "cloudtrail.json", events)
    assert any(e["on_behalf_of"].get("subject") == s["identitySubject"] for e in events), "No attested identity in CloudTrail"
    s["identityVerified"] = s["runtimeVersion"]
    s["identityVerifiedAt"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    write_json(STATE, s)
    write_json(OUTPUT / "summary.json", {
        "status": "PASS", "runtime_id": s["runtimeId"], "runtime_version": s["runtimeVersion"],
        "subject": s["identitySubject"], "issuer": s["identityProviderArn"],
        "identity_checks": 3, "same_role_other_agent": "DENIED", "model": model,
        "box_denials": boundary["denied_calls"], "isolation_checks": len(boundary["boundary_checks"]),
        "cloudtrail_identity_events": len(events), "sessions_stopped": True,
        "negative_runtime_deleted": True})
    print("PASS: identity, same-role impostor, model, Box and CloudTrail", flush=True)


if __name__ == "__main__":
    main()
