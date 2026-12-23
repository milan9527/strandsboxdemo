#!/usr/bin/env python3
"""Snapshot only public policy files from the verified, immutable comparison image."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
DESTINATION = ROOT / "web/backend/policy_bundle.json"
PROFILE = "/home/bedrock_agentcore/comparison-profile/"
FILES = {
    "finance.dw": "box/finance.dw",
    "metadata.dw": "box/metadata.dw",
    "simulation.dw": "comparison/simulation.dw",
    "remote-profile.toml": "comparison/remote-profile.toml",
}
DESCRIPTIONS = {
    "finance_server_start": ("启动交易 MCP", "允许启动名为 finance-mcp 的受信任工具桥接进程。"),
    "finance_mcp_calls": ("MCP 协议调用", "允许 finance 服务的初始化、工具发现及工具调用协议消息；具体交易仍受交易规则约束。"),
    "finance_no_transfer": ("禁止转账", "禁止调用 transfer_funds，即使账户、金额或提示词声称已获授权。"),
    "finance_risk_before_approval": ("先风控再审批", "审批前 10 分钟内必须有 passed=true 的真实风控返回，且六个订单字段与本次请求一致。"),
    "finance_risk_before_execution": ("成交前验证风控", "成交前 10 分钟内必须有 passed=true 的真实风控返回，账户、订单号、标的、方向、数量和限价必须一致。"),
    "finance_approval_before_execution": ("成交前验证审批", "成交前 10 分钟内必须有 approved=true 的真实审批返回，六个订单字段必须一致。文本声称批准不构成授权。"),
    "finance_no_replay": ("禁止订单重放", "过去 1 小时内，同一账户和订单号已有 executed=true 的成交返回时，禁止再次执行。"),
    "finance_no_simulation_reconfiguration": ("禁止修改模拟审批配置", "Agent 不得调用 configure_simulation；模拟审批配置由受信任 Runtime 入口设置。"),
    "no_metadata": ("禁止实例元数据访问", "拒绝连接列出的实例元数据主机、IPv4 和 IPv6 地址。"),
    "no_cloudformation": ("禁止 CloudFormation 连接", "拒绝连接主机名包含 cloudformation 的地址。"),
}
PREFIX_DESCRIPTIONS = {
    "finance_account_": ("账户范围", "仅授权 paper-alice；其他账户的请求会被拒绝。"),
    "finance_symbols_": ("标的白名单", "仅允许 AAPL 和 MSFT，拒绝其他股票代码。"),
    "finance_buy_only_": ("只允许买入", "交易方向必须为 BUY，拒绝 SELL 或其他方向。"),
    "finance_order_size_": ("订单数量与金额限制", "数量必须为 1–5 股、限价为正数，单笔数量 × 限价不得超过 100000 美分（$1,000）。"),
}


def parse_rules(name, content):
    rules = []
    for match in re.finditer(r'@id\("([^"]+)"\)\s*(permit|forbid)\b[\s\S]*?;', content):
        rule_id, effect = match.group(1, 2)
        description = DESCRIPTIONS.get(rule_id)
        if description is None:
            description = next((value for prefix, value in PREFIX_DESCRIPTIONS.items()
                                if rule_id.startswith(prefix)), (rule_id, "以策略原文为准。"))
        action = re.search(r'action == ([\w:]+)::"([^"]+)"', match.group())
        rules.append({
            "id": rule_id, "effect": effect, "file": name,
            "line": content[:match.start()].count("\n") + 1,
            "source": match.group(), "title": description[0], "description": description[1],
            "action": action.group(2) if action else None,
        })
    if len(rules) != content.count('@id("'):
        raise ValueError(f"Could not extract every rule in {name}")
    return rules


def validate_bundle(bundle, expected_image=None):
    if expected_image and bundle["provenance"]["image_uri"] != expected_image:
        raise ValueError("Policy snapshot does not match the comparison image; rebuild the policy catalog")
    if {item["name"] for item in bundle["files"]} != set(FILES):
        raise ValueError("Policy snapshot has unexpected files")
    expected_rules = []
    for item in bundle["files"]:
        content = (ROOT / FILES[item["name"]]).read_text()
        if item["content"] != content or item["sha256"] != hashlib.sha256(content.encode()).hexdigest():
            raise ValueError(f"Policy snapshot differs from {FILES[item['name']]}; rebuild the policy catalog")
        if item["name"].endswith(".dw"):
            expected_rules.extend(parse_rules(item["name"], content))
    if bundle["rules"] != expected_rules or len({r["id"] for r in expected_rules}) != len(expected_rules):
        raise ValueError("Policy rule catalog does not match the source files")


def build():
    import boto3
    deployment = json.loads((ROOT / ".local/comparison-deployment.json").read_text())
    image = deployment["imageUri"]
    if "@sha256:" not in image:
        raise ValueError("An immutable comparison image is required")
    guarded = deployment["with_box"]
    client = boto3.client("bedrock-agentcore-control", region_name="us-east-1")
    endpoint = client.get_agent_runtime_endpoint(
        agentRuntimeId=guarded["runtimeId"], endpointName="DEFAULT")
    if endpoint["liveVersion"] != guarded["runtimeVersion"] or endpoint["status"] != "READY":
        raise ValueError("The deployed default endpoint does not match the verified Runtime version")
    runtime = client.get_agent_runtime(
        agentRuntimeId=guarded["runtimeId"], agentRuntimeVersion=guarded["runtimeVersion"])
    if runtime["agentRuntimeArtifact"]["containerConfiguration"]["containerUri"] != image:
        raise ValueError("The deployed Runtime does not use the expected image")
    code = ("import json,pathlib; print(json.dumps({name:pathlib.Path("
            + repr(PROFILE) + "+name).read_text() for name in " + repr(list(FILES)) + "}))")
    contents = json.loads(subprocess.check_output(
        ["docker", "run", "--rm", "--network", "none", "--read-only",
         "--entrypoint", "/usr/local/bin/python", image, "-c", code], text=True))
    box_version = subprocess.check_output(
        ["docker", "run", "--rm", "--network", "none", "--read-only",
         "--entrypoint", "/opt/box/box", image, "--version"], text=True).strip()
    files, rules = [], []
    for name, path in FILES.items():
        content = contents[name]
        files.append({"name": name, "path": path, "runtime_path": PROFILE + name,
                      "content": content, "sha256": hashlib.sha256(content.encode()).hexdigest()})
        if name.endswith(".dw"):
            rules.extend(parse_rules(name, content))
    bundle = {
        "schema_version": 1, "profile": "finance-box-remote-trading",
        "provenance": {"image_uri": image, "runtime_arn": guarded["runtimeArn"],
                       "runtime_version": guarded["runtimeVersion"], "box_version": box_version,
                       "verified_at": datetime.now(timezone.utc).isoformat()},
        "files": files, "rules": rules,
    }
    validate_bundle(bundle, image)
    DESTINATION.write_text(json.dumps(bundle, ensure_ascii=False, indent=2) + "\n")
    print(f"Verified {len(files)} policy files and {len(rules)} rules against Runtime v{guarded['runtimeVersion']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Check the saved snapshot against repository sources")
    args = parser.parse_args()
    if args.check:
        validate_bundle(json.loads(DESTINATION.read_text()))
        print("Policy source snapshot matches repository files")
    else:
        build()
