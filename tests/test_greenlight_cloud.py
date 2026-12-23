"""Exercise all three generated policy sets on each actual AWS enforcement route."""
import argparse
import json
from pathlib import Path
import sys
import time
import uuid
import boto3

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "web/backend"))
from greenlight.jobs import execute, verify_execution, reconcile
from greenlight.author import fingerprint, validate_policies
from greenlight.catalog import SCENARIOS, TARGETS, scenario


class Store:
    def __init__(self, directory, region):
        web = json.loads((ROOT / ".local/web-deployment.json").read_text())
        self.table = boto3.resource("dynamodb", region_name=region).Table(web["table"])
        self.directory = directory

    def save_run(self, run):
        path = self.directory / (run["template"] + "-" + run["target"] + ".json")
        path.write_text(json.dumps(run, ensure_ascii=False, indent=2))

    def unlock(self, owner, run_id):
        pass


def certify(config, state_path, directories):
    """Combine complete evidence after a target-specific fix without rerunning other targets."""
    candidates = [json.loads(file.read_text()) for directory in directories for file in Path(directory).glob("*.json")]
    destination = ROOT / ".local/greenlight-cloud" / ("verified-" + str(int(time.time())))
    selected = []
    control = boto3.client("bedrock-agentcore-control", region_name=config["region"])
    live_author = control.get_agent_runtime(agentRuntimeId=config["author"]["runtime_id"])
    assert live_author["status"] == "READY" and live_author["agentRuntimeVersion"] == config["author"]["runtime_version"]
    for target in ("box", "agentcore"):
        live = control.get_agent_runtime(agentRuntimeId=config[target]["runtime_id"])
        assert live["status"] == "READY" and live["agentRuntimeVersion"] == config[target]["runtime_version"]
        for identifier in SCENARIOS:
            matches = [r for r in candidates if r.get("status") == "complete" and r.get("target") == target
                and r.get("template") == identifier and r["greenlight"]["runtime_arn"] == config[target]["runtime_arn"]
                and r["greenlight"].get("proposal", {}).get("provenance", {}).get("runtime_version") == config["author"]["runtime_version"]
                and r["greenlight"]["runtime_version"] == config[target]["runtime_version"]]
            assert matches, (target, identifier, "Missing complete evidence for this Runtime version")
            run = max(matches, key=lambda r: r["created_at"])
            data = run["greenlight"]
            business = scenario(identifier, run["limit_cents"])
            assert data["scenario"]["requirements"] == data["proposal"]["input"]["requirements"] == business["requirements"]
            assert data["proposal"]["input"]["business_context"] == business["business_context"]
            validate_policies(data["proposal"]["policies"], data["scenario"], target, config["gateway_arn"])
            provenance = data["proposal"]["provenance"]
            assert provenance["generator"] == "AWS Greenlight for Agents" and provenance["records_sha256"]
            assert {"authoring.gate check", "authoring.requirements record", "project.checks run"}.issubset(provenance["operations"])
            assert run["session_stopped"] and run["model_calls"] > len(data["attempts"])
            assert data["task"]["execution_mode"] == "model"
            assert data["verification"]["verified"] and len(data["verification"]["properties"]) == 10
            assert all(p["status"] == "verified" and p["receipt"]["http_status"] == 200
                and p["receipt"]["request_id"] for p in data["verification"]["properties"])
            assert fingerprint(data["proposal"]["policies"]) == data["application"]["policy_sha256"]
            assert data["application"]["runtime_proof"]["policy_sha256"] == data["application"]["policy_sha256"]
            prefix = data["cases"][0]["calls"][0]["arguments"]["request_id"].removesuffix("-normal")
            reconcile(data["probes"], data["ledger"])
            verify_execution(data, data["scenario"], prefix)
            selected.append(run)
    destination.mkdir(parents=True)
    for run in selected:
        (destination / (run["template"] + "-" + run["target"] + ".json")).write_text(json.dumps(run, ensure_ascii=False, indent=2))
    config["verifiedVersions"] = {t: config[t]["runtime_version"] for t in ("box", "agentcore")}
    config["verifiedAuthorVersion"] = config["author"]["runtime_version"]
    config["verification_report"] = str(destination.relative_to(ROOT))
    state_path.write_text(json.dumps(config, indent=2) + "\n")
    print("Certified six actual model workflows:", destination, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", choices=["box", "agentcore", "all"], default="all")
    parser.add_argument("--scenario", choices=[*SCENARIOS, "all"], default="all")
    parser.add_argument("--mode", choices=["model", "fixed"], default="model")
    parser.add_argument("--certify-from", nargs="+", metavar="DIRECTORY")
    args = parser.parse_args()
    path = ROOT / ".local/greenlight-deployment.json"
    config = json.loads(path.read_text())
    if args.certify_from:
        certify(config, path, args.certify_from)
        raise SystemExit(0)
    directory = ROOT / ".local/greenlight-cloud" / str(time.time_ns())
    directory.mkdir(parents=True)
    print("Evidence:", directory, flush=True)
    store = Store(directory, config["region"])
    targets = ("box", "agentcore") if args.target == "all" else (args.target,)
    scenarios = SCENARIOS if args.scenario == "all" else (args.scenario,)
    for target in targets:
        for identifier in scenarios:
            run = {"id": "greenlight-test-" + uuid.uuid4().hex, "owner": "cloud-verification", "scenario": "greenlight",
                "template": identifier, "target": target, "created_at": int(time.time() * 1000),
                "limit_cents": SCENARIOS[identifier]["limit_cents"], "uses_model": True,
                "name": "Greenlight · " + SCENARIOS[identifier]["title"] + " · " + TARGETS[target]}
            execute(run, store, mode=args.mode, config=config)
            assert run["status"] == "complete", run.get("error")
            assert run["session_stopped"], "Runtime session was not confirmed stopped"
            assert run["greenlight"]["verification"]["verified"]
            assert len(run["greenlight"]["verification"]["properties"]) == 10
            assert run["greenlight"]["summary"]["verified"]
            print(json.dumps({"scenario": identifier, "target": target, "status": "PASS",
                "summary": run["greenlight"]["summary"], "model_calls": run["model_calls"]}), flush=True)
    if args.target == "all" and args.scenario == "all" and args.mode == "model":
        certify(config, path, [directory])
