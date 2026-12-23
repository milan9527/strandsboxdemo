#!/usr/bin/env python3
"""Build the README architecture SVG using the vendored official AWS icons."""

import copy
from pathlib import Path
import re
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", NS)


def element(parent, tag, attrs=None, text=None):
    node = ET.SubElement(parent, f"{{{NS}}}{tag}",
                         {key: str(value) for key, value in (attrs or {}).items()})
    node.text = text
    return node


def main():
    svg = ET.Element(f"{{{NS}}}svg", {
        "width": "1600", "height": "2550", "viewBox": "0 0 1600 2550",
        "role": "img", "aria-labelledby": "title description",
    })
    element(svg, "title", {"id": "title"}, "FinGuard — AWS 总体架构")
    element(svg, "desc", {"id": "description"},
            "AWS 官方服务图标展示四个演示模块、九个 AgentCore Runtime 和三个 Gateway。"
            "浏览器经全球 CloudFront 访问私有 S3 前端，API 经 VPC Origin、内部 ALB 到 ECS。"
            "VPC 中的公共子网承载 ALB 和 ECS，ECS 入站仅允许 ALB；托管服务位于 VPC 之外。"
            "Cognito 负责登录，DynamoDB 保存网页会话和记录，Secrets Manager 保存网页密钥。"
            "身份模块验证 IAM for agents 的 S3 访问。Box 模块的两个 Agent Runtime 调用独立 MCP Runtime。"
            "Policy 模块的两个 Agent Runtime 分别调用各自 Gateway；启用 Policy 的 Gateway 先查询"
            "Policy Engine，ALLOW 才调用 Lambda，DENY 不调用交易工具。另一侧未绑定 Policy。"
            "相同 Lambda 交易服务在另一张 DynamoDB 表中隔离两侧账本。ECS 独立核对账本和 AWS 授权证据。"
            "Greenlight 模块按业务生成并验证策略，可选 Box Runtime 或 Runtime、Gateway、Policy 执行路径。"
            "Bedrock、IAM、ECR、CloudWatch 与 X-Ray 提供共享支撑。账户、资金、行情和审批均为模拟数据。")
    element(svg, "style", text="""
      text {font-family:Arial,"Noto Sans CJK SC","Microsoft YaHei",sans-serif;fill:#232f3e}
      .title {font-size:30px;font-weight:700}
      .subtitle {font-size:18px;fill:#526170}
      .group {font-size:20px;font-weight:600}
      .service {font-size:19px;font-weight:600}
      .caption {font-size:17px;fill:#526170}
      .note {font-size:15px;fill:#526170}
      .flow-label {font-size:15px;fill:#526170}
      .policy-label {font-size:15px;fill:#9b243c}
      .box-label {font-size:17px;font-weight:600;fill:#245d4d}
    """)
    defs = element(svg, "defs")
    for name, color in (("request", "#526170"), ("policy", "#c93450")):
        marker = element(defs, "marker", {
            "id": f"{name}-arrow", "viewBox": "0 0 10 10", "refX": 9, "refY": 5,
            "markerWidth": 7, "markerHeight": 7, "orient": "auto-start-reverse",
        })
        element(marker, "path", {"d": "M 1 1 L 9 5 L 1 9", "fill": "none",
                                 "stroke": color, "stroke-width": 1.5})

    # Prefix every original ID and reference to avoid collisions between assets.
    for file in sorted((ROOT / "docs/aws-icons").glob("*.svg")):
        original = ET.parse(file).getroot()
        symbol = element(defs, "symbol", {
            **{key: value for key, value in original.attrib.items()
               if key not in {"width", "height", "id"}},
            "id": f"aws-{file.stem}",
        })
        ids = {node.get("id"): f"aws-{file.stem}-{index}"
               for index, node in enumerate(original.iter()) if node.get("id")}
        for original_child in original:
            child = copy.deepcopy(original_child)
            for node in child.iter():
                for key, value in list(node.attrib.items()):
                    if key == "id":
                        node.set(key, ids[value])
                    elif key.endswith("href") and value.startswith("#"):
                        node.set(key, "#" + ids[value[1:]])
                    else:
                        node.set(key, re.sub(r"url\(#([^)]+)\)",
                                            lambda match: f"url(#{ids[match[1]]})", value))
            symbol.append(child)

    def text(x, y, value, cls="caption", anchor="start", **attrs):
        return element(svg, "text", {"x": x, "y": y, "class": cls,
                                     "text-anchor": anchor, **attrs}, value)

    def rect(x, y, width, height, color="#d5dbe1", fill="white", dash=None, **attrs):
        return element(svg, "rect", {
            "x": x, "y": y, "width": width, "height": height,
            "stroke": color, "fill": fill, "stroke-width": 1.5,
            **({"stroke-dasharray": dash} if dash else {}), **attrs,
        })

    def icon(name, x, y, size=48):
        return element(svg, "use", {"href": f"#aws-{name}", "x": x, "y": y,
                                    "width": size, "height": size})

    def line(path, *, policy=False, arrow=True, both=False):
        kind = "policy" if policy else "request"
        return element(svg, "path", {
            "d": path, "fill": "none", "stroke": "#c93450" if policy else "#526170",
            "stroke-width": 1.6, "stroke-linejoin": "round",
            **({"stroke-dasharray": "6 5"} if policy else {}),
            **({"marker-end": f"url(#{kind}-arrow)"} if arrow else {}),
            **({"marker-start": f"url(#{kind}-arrow)"} if both else {}),
        })

    def service(name, cx, y, title, caption, note=None, size=52):
        icon(name, cx - size / 2, y, size)
        text(cx, y + size + 28, title, "service", "middle")
        text(cx, y + size + 53, caption, "caption", "middle")
        if note:
            text(cx, y + size + 77, note, "note", "middle")

    def module(y, height, title, subtitle=None):
        rect(410, y, 1105, height, color="#b9c2ca")
        text(432, y + 31, title, "group")
        if subtitle:
            text(432, y + 59, subtitle, "caption")

    rect(0, 0, 1600, 2550, color="white")
    text(36, 48, "FinGuard | AWS 总体架构", "title")
    text(36, 80, "Strands Box 与 AgentCore Policy 安全对比 · 四个模块 / 九个 Runtime / 三个 Gateway", "subtitle")

    # CloudFront is global; only ALB and ECS are placed in the customer VPC.
    rect(150, 125, 1420, 2370, color="#232f3e")
    rect(168, 108, 177, 34, color="white")
    icon("cloud", 176, 109, 32)
    text(221, 133, "AWS Cloud", "group")
    rect(350, 172, 1195, 2299, color="#00a4a6", dash="7 5")
    rect(367, 154, 278, 35, color="white")
    icon("region", 375, 157, 28)
    text(415, 181, "Region · us-east-1", "group")
    rect(410, 375, 1105, 185, color="#8c4fff")
    icon("vpc", 420, 383, 28)
    text(460, 405, "Amazon VPC", "group")
    rect(430, 418, 1065, 125, color="#7aa116", fill="#fbfdf7")
    icon("subnet", 438, 423, 24)
    text(472, 440, "Public subnets · 内部 ALB · ECS 入站仅允许 ALB 安全组", "note")

    module(625, 165, "01  身份验证 · 1 个 Runtime")
    module(825, 370, "02  边界对比 · 3 个 Runtime · 19 个场景",
           "相同模型、Agent、工具、镜像与 IAM 角色；两侧账本按会话隔离")
    module(1230, 505, "03  AgentCore Policy · 2 个 Runtime + 2 个 Gateway · 16 个场景",
           "相同 Agent 镜像与交易工具；每侧使用专用 IAM 角色；均不启动 Box")

    # Shared entry and application state. Connectors precede services and labels.
    line("M 116 245 H 222")
    text(164, 230, "HTTPS", "flow-label", "middle")
    line("M 278 245 H 496")
    text(387, 229, "OAC", "flow-label", "middle")
    line("M 250 336 V 487 H 500")
    text(267, 468, "VPC Origin · /api/*", "flow-label")
    line("M 725 487 H 1015")
    text(870, 471, "HTTP · FastAPI", "flow-label", "middle")
    line("M 1140 450 V 358 H 795 V 337")
    line("M 1070 358 V 337")
    line("M 1140 358 H 1365 V 337")
    text(1158, 395, "登录 / 会话 / 配置", "flow-label")

    # ECS invokes eight agent runtimes; the ninth Runtime is the independent MCP server.
    line("M 1140 543 V 588 H 382 V 1885", arrow=False)
    text(770, 579, "ECS → IAM · InvokeAgentRuntime", "flow-label", "middle")
    line("M 382 711 H 455")
    line("M 382 958 H 435")
    line("M 382 1098 H 435")
    line("M 382 1470 H 435")
    line("M 382 1610 H 435")

    # Generic browser drawing is deliberately distinct from the AWS service icons.
    rect(46, 221, 68, 49, color="#526170", **{"stroke-width": 2})
    line("M 46 234 H 114", arrow=False)
    for x in (54, 62, 70):
        element(svg, "circle", {"cx": x, "cy": 228, "r": 1.5, "fill": "#526170"})
    text(80, 300, "浏览器", "service", "middle")
    text(80, 325, "React 工作台", "note", "middle")
    service("cloudfront", 250, 219, "CloudFront", "全球网页入口")
    service("s3", 524, 219, "Amazon S3", "私有 React 前端桶")
    service("cognito", 795, 219, "Amazon Cognito", "用户登录认证")
    service("dynamodb", 1070, 219, "Amazon DynamoDB", "网页会话 / 记录 / 锁")
    service("secrets", 1365, 219, "Secrets Manager", "源站密钥 / 登录备份")
    icon("alb", 505, 460, 52)
    text(575, 480, "Application Load Balancer", "service", **{"style": "font-size:18px"})
    text(575, 509, "内部 ALB · CloudFront 源站", "caption")
    icon("ecs", 1020, 460, 52)
    text(1090, 480, "Amazon ECS on Fargate", "service")
    text(1090, 509, "FastAPI · 任务编排与证据汇总", "caption")

    # 01. Independent IAM for agents verification does not invoke a model or Box.
    icon("agentcore", 460, 685, 48)
    text(525, 706, "AgentCore Runtime", "service")
    text(525, 733, "IAM for agents 身份验证", "caption")
    line("M 765 709 H 1025")
    text(895, 692, "工作负载身份 · S3 授权", "flow-label", "middle")
    icon("s3", 1035, 685, 48)
    text(1100, 706, "Amazon S3", "service")
    text(1100, 733, "私有身份验证资源", "caption")
    text(432, 772, "正确身份 200 / 错误或缺失身份 403 · 此模块不运行 Box 或模型", "note")

    # 02. Box wraps the agent process, while the MCP service remains independent.
    for y, enabled in ((900, True), (1040, False)):
        rect(435, y, 450, 116, color="#01a88d")
        icon("agentcore", 449, y + 15, 44)
        text(510, y + 32, f"AgentCore Runtime · {'有' if enabled else '无'} Box", "service")
        rect(510, y + 46, 355, 56,
             color="#378575" if enabled else "#c5cdd4",
             fill="#f1f8f4" if enabled else "#ffffff")
        text(526, y + 69, "Strands Agent · Box 沙箱" if enabled else "同一 Strands Agent",
             "box-label" if enabled else "caption")
        text(526, y + 91, "工具授权 / 文件 / 网络 / 凭据" if enabled else "直接调用工具 · 不执行 Box 策略", "note")
    rect(1120, 930, 365, 210, color="#01a88d")
    icon("agentcore", 1138, 948, 48)
    text(1203, 969, "AgentCore Runtime", "service")
    text(1203, 997, "独立交易 MCP 服务", "caption")
    text(1138, 1035, "SQLite 模拟账本 · 两侧会话隔离", "caption")
    text(1138, 1068, "报价 / 余额 / 持仓 / 订单幂等", "caption")
    text(1138, 1111, "IAM 认证 · 不重复执行 Box 授权", "note")
    line("M 885 958 H 1002 V 973 H 1120")
    text(1002, 944, "IAM · 获准调用", "flow-label", "middle")
    line("M 885 1098 H 1002 V 1083 H 1120")
    text(1002, 1124, "IAM · 直接调用", "flow-label", "middle")
    text(432, 1177, "Box 在受信任侧检查工具请求和历史，代理并签名模型与 MCP 调用。", "note")

    # 03. Gateway asks Policy for a decision; only Gateway invokes the Lambda tool.
    rect(850, 1315, 310, 80, color="#01a88d")
    icon("agentcore", 865, 1329, 40)
    text(920, 1348, "AgentCore Policy", "service")
    text(920, 1373, "18 Cedar + 4 Dogwood", "note")
    text(1183, 1342, "ENFORCE", "service", **{"style": "fill:#9b243c"})
    text(1183, 1370, "查询授权 → 返回 ALLOW / DENY", "policy-label")
    line("M 1005 1396 V 1420", policy=True, both=True)

    for y, enabled in ((1420, True), (1560, False)):
        label = "有" if enabled else "无"
        rect(435, y, 340, 100, color="#01a88d")
        icon("agentcore", 449, y + 14, 40)
        text(505, y + 34, f"Runtime · {label} Policy", "service")
        text(450, y + 67, "Strands Agent · 独立 IAM 角色", "note")
        text(450, y + 89, "仅可调用本侧 Gateway", "note")
        line(f"M 775 {y + 50} H 850")
        text(812, y + 35, "IAM", "flow-label", "middle")
        rect(850, y, 310, 100, color="#01a88d")
        icon("agentcore", 864, y + 14, 40)
        text(920, y + 34, f"Gateway · {label} Policy", "service")
        text(865, y + 67, "工具前授权 · IAM / MCP" if enabled else "IAM / MCP · 未绑定 Policy", "note")
        text(865, y + 89, "DENY 不调用 Lambda" if enabled else "直接转发相同工具请求", "policy-label" if enabled else "note")
    rect(1230, 1440, 255, 90, color="#ed7100")
    icon("lambda", 1244, 1454, 40)
    text(1300, 1474, "AWS Lambda", "service")
    text(1245, 1512, "同一交易服务 · 余额 / 幂等", "note")
    line("M 1160 1470 H 1230")
    text(1195, 1457, "ALLOW", "flow-label", "middle")
    line("M 1160 1610 H 1195 V 1505 H 1230")
    text(1194, 1633, "直接", "flow-label", "middle")
    line("M 1357 1530 V 1570")
    text(1371, 1556, "状态快照", "flow-label")
    rect(1230, 1570, 255, 90, color="#c925d1")
    icon("dynamodb", 1244, 1584, 40)
    text(1298, 1604, "Amazon DynamoDB", "service", **{"style": "font-size:17px"})
    text(1245, 1642, "独立会话账本 · TTL 24h", "note")
    text(432, 1694, "Agent 无权直连 Lambda、账本表或另一侧 Gateway；Lambda 保留业务约束，不重复策略授权。", "note")
    text(432, 1720, "ECS 经受信任观察接口读取账本，按 Trace ID 关联 AWS 决策、命中规则和实际工具结果。", "note")

    # 04. The official Greenlight plugin authors inside its own Runtime.
    module(1770, 475, "04  Greenlight · 策略生成、验证与应用 · 3 个 Runtime + 1 个 Gateway",
           "三个金融场景；每次选择一条执行路径，生成策略须通过独立业务属性验证")
    line("M 382 1885 H 435")
    rect(435, 1845, 340, 85, color="#8c4fff")
    icon("agentcore", 449, 1860, 40)
    text(505, 1878, "Greenlight 官方插件", "service")
    text(450, 1910, "Runtime · agent-policies + Bedrock", "note")
    line("M 775 1885 H 850")
    text(812, 1870, "策略", "flow-label", "middle")
    rect(850, 1845, 635, 85, color="#8c4fff")
    text(870, 1878, "AWS Greenlight · Analyze / Simulate / CheckAction", "service")
    text(870, 1910, "按目标工具与历史 schema 分析、证明业务属性；保留 AWS 回执", "note")
    line("M 1165 1930 V 1960 H 660 V 1990")
    line("M 1165 1960 H 1245 V 1990")
    text(910, 1952, "验证通过 → 选择一条路径", "flow-label", "middle")
    rect(435, 1990, 450, 180, color="#01a88d")
    icon("agentcore", 449, 2005, 40)
    text(505, 2027, "Runtime · Strands Box", "service")
    text(450, 2061, "加载精确策略版本 · 工具前授权", "caption")
    text(450, 2094, "受信任 MCP 服务 · 独立本地模拟账本", "caption")
    text(450, 2145, "核对 Box 决策、命中规则与服务回执", "note")
    rect(1005, 1990, 480, 180, color="#01a88d")
    icon("agentcore", 1019, 2005, 40)
    text(1075, 2027, "Runtime → Gateway + Policy", "service")
    text(1020, 2061, "专用 Engine · ENFORCE · 任务锁", "caption")
    icon("lambda", 1020, 2078, 30)
    icon("dynamodb", 1060, 2078, 30)
    text(1102, 2101, "独立金融服务与会话账本", "caption")
    text(1020, 2145, "核对 AWS 授权 Trace 与独立服务回执", "note")
    text(432, 2220, "证券交易 / 供应商付款 / 客户退款 · 显示生成原文、证明前提、逐次输入输出与实际拦截规则", "note")

    # Dependencies are grouped without long crossing edges; this is not a data path.
    rect(410, 2287, 1105, 160, color="#b9c2ca")
    rect(426, 2272, 180, 30, color="white")
    text(438, 2294, "共享 AWS 服务", "group")
    text(1495, 2294, "依赖关系省略连线", "note", "end")
    service("bedrock", 548, 2312, "Amazon Bedrock", "Claude · 真实模型", size=42)
    service("iam", 817, 2312, "AWS IAM", "角色 / 临时凭据 / 最小权限", size=42)
    service("ecr", 1077, 2312, "Amazon ECR", "ARM64 容器镜像", size=42)
    icon("cloudwatch", 1291, 2312, 42)
    icon("xray", 1347, 2312, 42)
    text(1340, 2382, "CloudWatch / X-Ray", "service", "middle")
    text(1340, 2407, "Box 审计 / Policy 决策", "caption", "middle")

    line("M 176 2525 H 223")
    text(235, 2530, "请求 / 数据访问", "note")
    line("M 420 2525 H 467", policy=True, both=True)
    text(479, 2530, "授权查询 / 决策", "note")
    text(1568, 2530, "账户、行情、资金和审批均为模拟数据 · AWS 官方服务图标", "note", "end")

    ET.indent(svg, space="  ")
    target = ROOT / "docs/architecture.svg"
    ET.ElementTree(svg).write(target, encoding="unicode", xml_declaration=False)
    with target.open("a") as file:
        file.write("\n")
    print(f"Rendered {target.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
