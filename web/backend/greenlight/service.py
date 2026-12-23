"""Use AWS Greenlight's official preview service model and retain AWS receipts."""
from pathlib import Path
import boto3
from botocore.config import Config


def client(region="us-east-1"):
    session = boto3.Session(region_name=region)
    session._session.get_component("data_loader").search_paths.insert(0, str(Path(__file__).with_name("models")))
    return session.client("greenlight", endpoint_url=f"https://greenlight.{region}.api.aws",
        config=Config(connect_timeout=10, read_timeout=180, retries={"max_attempts": 2, "mode": "standard"}))


def receipt(response):
    metadata = response.get("ResponseMetadata", {})
    return {"request_id": metadata.get("RequestId"), "http_status": metadata.get("HTTPStatusCode")}


def verify(policies, schema, checks, target, region="us-east-1", emit=None):
    service = client(region)
    environment = "AGENT_CORE" if target == "agentcore" else "STRANDS_BOX"
    inputs = {"policies": [{"id": row["id"], "text": row["statement"]} for row in policies],
              "schema": schema, "environment": environment}
    analysis = service.analyze_policies(**inputs)
    report = {"service": "AWS Greenlight", "environment": environment,
              "analysis": {k: v for k, v in analysis.items() if k != "ResponseMetadata"},
              "analysis_receipt": receipt(analysis), "properties": [], "expected_properties": len(checks), "verified": False,
              "scope": "业务工具授权及当前会话历史；不包含 IAM、网络或操作系统隔离的证明",
              "assumptions": ["工具返回符合声明的 schema；approved 来自受信任业务服务。",
                  "每次验证从新会话开始，历史事件按目标平台的请求、响应及关联规则记录。",
                  "标识符按工具接收的精确字符串比较；金额字段为整数分。"],
              "limitations_url": "https://docs.aws.amazon.com/greenlight/latest/userguide/limitations.html"}
    if emit:
        emit(report)
    for check in checks:
        response = service.check_action(**inputs, action=check["action"], when=check["when"], claim=check["claim"])
        result = response["result"]
        status = "verified" if "holds" in result else "not_verified" if "fails" in result else "inconclusive"
        report["properties"].append({**check, "status": status, "result": result, "receipt": receipt(response)})
        if emit:
            emit(report)
    report["verified"] = bool(checks) and len(report["properties"]) == len(checks) and all(
        row["status"] == "verified" for row in report["properties"])
    if emit:
        emit(report)
    return report
