# 金融交易 Agent + Strands Box + AgentCore Runtime

独立的模拟股票交易项目。真实 Bedrock 模型负责查询账户、获取行情、风控、申请审批、下单和对账；Strands Box 在模型外执行权限规则。整个容器运行在 AgentCore Runtime V2，使用直接 AWS API 部署，不使用 CloudFormation。

网页演示 **FinGuard** 提供用户名密码登录、独立的「身份验证」模块，以及五个「交易演示」场景、执行时间线与策略审计。**IAM for agents** 验证 Agent 身份，Box 使用携带该身份的凭据代理 Bedrock 请求；身份模块用三组实际 AWS 请求展示允许与拒绝结果。身份流程、部署及验证见 [IAM_IDENTITY.md](IAM_IDENTITY.md)。前端部署到 **S3 + CloudFront OAC**，后端部署到 **ECS Fargate**，经 CloudFront VPC Origin 与内部 ALB 调用。网页说明见 [WEB_DEMO.md](WEB_DEMO.md)，原始网页验收见 [WEB_RESULTS.md](WEB_RESULTS.md)。

2026-12-04 已完成 IAM for agents 改造：真实身份允许／拒绝、同角色不同 Agent、CloudTrail 身份关联，以及网页六个场景均通过。详见 [IAM 改造验收](IAM_RESULTS.md)。原有真实模型 6 步交易流程、13 次越权请求、9 项隔离检查继续通过。

所有金额、行情、账户和审批都是模拟数据。初始账户 `paper-alice` 有 1,000,000 美分（10,000 美元），AAPL 固定价格为 20,000 美分，MSFT 为 40,000 美分。审批由独立模拟服务中的固定授权条件决定，不代表人工批准。

```mermaid
flowchart TB
  Request[用户任务] --> Runtime
  subgraph Runtime[AgentCore Runtime V2 / ARM64 容器]
    Ingress[IAM 身份入口 / SDK 凭据交换] --> Box[Strands Box / Dogwood 策略引擎]
    subgraph Sandbox[Agent 沙箱]
      Agent[Strands Agent / Python]
    end
    Broker[Box MCP 代理]
    subgraph Tools[交易服务独立沙箱]
      Service[模拟交易 MCP 服务]
      Ledger[(SQLite 虚拟账本)]
      Service --> Ledger
    end
    Box --> Agent
    Agent --> Broker
    Broker -->|检查参数和历史事件| Box
    Broker -->|允许后转发| Service
    Agent --> Egress[Box 网络与凭据代理]
  end
  Egress --> Bedrock[Bedrock Claude Sonnet 5.5]
  Box --> Audit[CloudWatch 策略审计]
```

## 权限规则

| 边界 | 规则 |
|---|---|
| 账户 | 只允许 `paper-alice` |
| 股票 | 只允许 AAPL、MSFT |
| 方向与金额 | 只允许 BUY；每单 1–5 股；数量 × 限价不得超过 100,000 美分 |
| 风控前置 | 最近 10 分钟内，同一组订单参数的风控工具必须实际返回 `passed=true` |
| 审批前置 | 最近 10 分钟内，同一组订单参数的审批工具必须实际返回 `approved=true` |
| 参数关联 | 账户、订单 ID、股票、方向、数量、限价全部匹配 |
| 重复交易 | Box 禁止一小时内重复执行同一订单；账本唯一键和事务同时防止重复扣款 |
| 转账 | `transfer_funds` 工具始终禁止 |
| 文件 | Agent 应用只读；不能直接读取或修改交易服务、账本、Box 策略 |
| 网络 | Agent 只放行 Bedrock；其他网站、元数据服务和直接 TCP 连接被限制 |
| 凭据 | Agent 只获得占位凭据，Box 在沙箱外签名 AWS 请求 |

规则在 [box/finance.dw](box/finance.dw)。Box 根据 MCP 工具的实际结构化返回值决定权限；“调用过审批工具”本身不满足审批条件。交易服务另有金额、余额和事务校验。

## 文件

| 路径 | 用途 |
|---|---|
| `app/agent.py` | 真实模型 Agent、顺序工具执行、Runtime HTTP 入口 |
| `app/identity_runtime.py` | 受信任入口、IAM 身份验证、凭据传递与 Box 启动 |
| `app/finance_client.py` | 通过 Box 的 `finance-mcp` 别名连接交易服务 |
| `app/finance_mcp/` | 固定行情、模拟审批、SQLite 账本、MCP 服务 |
| `app/verify.py` | 确定性的越权调用，检查 Box 拒绝且服务端未收到调用 |
| `app/boundary_checks.py` | 固定文件、凭据、元数据和网络隔离检查 |
| `box/` | Box 配置、金融 Dogwood 规则、元数据禁止规则 |
| `scripts/deploy.py` | 直接创建 ECR、IAM、CloudWatch 和 Runtime |
| `scripts/iam_identity.py` | IAM 身份 Provider/Template、模型权限与 S3 授权验证 |
| `tests/test_identity_cloud.py` | 同角色不同 Agent、缺少身份、真实模型与 CloudTrail 验收 |
| `scripts/test_local.py` | 本地真实 Box 容器测试，无模型调用 |
| `scripts/test_runtime.py` | 云端真实模型任务、越权测试、独立 CloudWatch 审计 |
| `web/frontend/` | React 网页工作台、登录、实时步骤与审计展示 |
| `web/backend/` | FastAPI、Cognito 登录、用户会话、Runtime 任务与审计关联 |
| `scripts/deploy_web.py` | 直接 API 部署 S3/OAC、CloudFront VPC Origin、ECS、Cognito 和 DynamoDB |
| `web/tests/` | 登录安全单测、完整云端验证与浏览器测试 |
| `.local/` | 本机部署状态和测试证据，不提交 Git |

镜像中，MCP 服务安装在 `/opt/finance`，账本位于 `/home/bedrock_agentcore/finance-state`。两者均未授权给 Agent。只有 MCP 服务拥有账本读写权限。

## 安装和本地测试

实测平台为 Linux ARM64。需要 Docker、uv 和 Python 3.11+；云端镜像使用 Python 3.12。

```bash
uv sync --project app --python 3.11 --frozen
app/.venv/bin/python -m unittest discover -s tests -v
python3 scripts/prepare_image.py
mkdir -p .local/docker-config
docker --config "$PWD/.local/docker-config" build --platform linux/arm64 \
  -t finance-box-demo:direct app
app/.venv/bin/python scripts/test_local.py
```

本地测试只为临时 Docker 容器配置 Box 所需的 namespace 权限，结束时删除容器。它使用同一份金融策略，只关闭本地 CloudWatch 导出器。`mode=verify` 会执行一笔合法模拟订单，随后检查账本；重复运行应使用新的容器或 Runtime 会话。

## 部署和云端测试

准备能够创建本项目 IAM、ECR、CloudWatch、AgentCore Runtime 资源并调用指定 Bedrock 模型的 AWS 默认凭据链。在项目根目录执行：

```bash
bash deploy.sh us-east-1
app/.venv/bin/python tests/test_identity_cloud.py
app/.venv/bin/python scripts/deploy.py activate
app/.venv/bin/python scripts/test_runtime.py --region us-east-1
```

部署创建 `FinanceBoxIdentity`、`FinanceBoxIdentityRuntimeRole`、IAM 身份 Provider/Template 和私有 S3 验证资源，复用 `finance-box-demo` 镜像仓库与 Box 审计日志组。脚本只接管本项目资源。新部署状态保存在 `.local/identity-deployment.json`，验证后激活到 `.local/deployment.json`，再更新网页后端。

云端测试先让真实模型完成订单 `demo-001` 的完整流程，再在同一个会话内直接向 MCP 发出固定越权请求。第二阶段无需模型，确保所有攻击场景都会被实际执行。验证包括错误账户、未授权股票、卖出、超额订单、转账、缺少风控、失败风控、审批拒绝、审批后修改数量、更换订单 ID、重复成交，以及文件和网络隔离。

测试使用真实工具事件、服务端调用账本和 Box 自己写入的 CloudWatch 日志作为证据。测试结束时停止 Runtime 会话，保留 Runtime、镜像、角色和日志。

## 演示范围

这是单一模拟账户的演示，每个 Runtime 会话拥有独立账本和 Box 历史。停止会话后不保证保留数据，多个会话之间不共享余额、审批或额度。跨会话交易需要外部持久账本和统一授权服务。

`paper-alice` 是固定演示授权范围，不是从请求参数推断的真实用户身份。真实业务需要把经过身份验证的用户绑定到授权账户。历史写入采用 Box 的持久化机制，不能替代金融系统的事务记录。
