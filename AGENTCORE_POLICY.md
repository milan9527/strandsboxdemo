# AgentCore Gateway + Policy 对比

独立模块以 AgentCore Gateway 上的 Policy Engine 执行金融工具授权。原有 Strands Box 对比和身份验证继续保留。

16 场景双侧真实模型验证与部署证据见 [验收报告](reports/2026-12-23-agentcore-policy/README.md)。

[项目完整架构图](docs/architecture.svg)包含三个演示模块、六个 Runtime、两个 Gateway，以及网页、凭据、账本和审计组件。下图展开 Policy 模块的工具调用和独立观察路径。

```mermaid
flowchart LR
  UI[网页与 ECS 后端] --> R1[Runtime Agent：启用 Policy]
  UI --> R2[Runtime Agent：未启用 Policy]
  R1 --> G1[Gateway：AWS IAM]
  R2 --> G2[Gateway：AWS IAM]
  G1 -. 授权请求 .-> P[Policy Engine：ENFORCE]
  P -. ALLOW 或 DENY .-> G1
  G1 -->|仅 ALLOW 转发| L[相同 Lambda 交易工具]
  G2 -->|未绑定 Policy Engine| L
  L --> D[独立会话账本：DynamoDB]
  UI -->|受信任 IAM 调用：初始化与快照| L
  G1 -. AuthorizeAction span .-> A[CloudWatch / X-Ray]
  UI -->|按 Trace ID 读取决策| A
```

两侧使用相同容器镜像、模型、自然语言用户消息和固定业务步骤，均不启动 Box。每侧拥有独立 Runtime、Gateway、策略会话和模拟账本。Runtime 角色只允许访问本侧 Gateway，不能直接调用交易 Lambda、账本表或另一侧 Gateway。无 Policy 侧保留 IAM 身份验证，但 Gateway 不绑定 Policy Engine。

交易 Lambda 复用原独立 MCP 服务的模拟交易逻辑，保留输入格式、报价、余额、持仓、订单幂等和事务一致性。账户授权、股票白名单、方向、额度、风控与审批前置条件由 Policy 执行。工具无法调用账本初始化或观察接口；这些接口只供受信任后端使用。

## 请求与证据时序

Policy Engine 返回授权决策，由 Gateway 决定是否调用 Lambda。独立观察接口属于同一个 Lambda 的管理分支，不是另一个对 Agent 发布的工具或独立服务。

```mermaid
sequenceDiagram
  participant W as ECS 任务后端
  participant R as AgentCore Runtime Agent
  participant G as 本侧 Gateway
  participant P as Policy Engine
  participant L as 交易 Lambda
  participant A as CloudWatch / X-Ray
  W->>L: 初始化隔离账本，绑定本侧 Gateway ID
  W->>R: 场景与后端生成的 Policy 会话 ID
  R->>G: IAM 签名工具请求、会话 ID、独立 Trace ID
  alt Gateway 启用 Policy
    G->>P: AuthorizeAction：身份、动作、输入与会话历史
    P-->>G: ALLOW 或 DENY，以及实际命中规则
    alt ALLOW
      G->>L: 调用工具
      L-->>G: 实际结果，例如 approved=false
      Note over G,P: 完成的工具响应作为会话历史供后续请求判定
    else DENY
      Note over G,L: 不调用 Lambda，返回工具执行拒绝
    end
    G-->>A: 授权决策与 determining policy IDs
  else Gateway 未绑定 Policy Engine
    G->>L: 直接调用相同工具
    L-->>G: 实际业务结果
  end
  G-->>R: 实际返回供模型继续处理
  R-->>W: 用户消息、模型输出与逐步工具结果
  W->>L: 独立读取最终账本与实际服务调用记录
  W->>A: 按 Trace ID、Gateway、Engine 和 ENFORCE 核对
  Note over W,A: 仅已核对的 DENY 计入 Policy 拦截；保存网页执行快照
```

Runtime 使用 IAM 执行角色的临时凭据，不使用写在 Box 内的长期 AWS key。Gateway 角色负责调用交易 Lambda 和 Policy；Lambda 角色负责自己的账本表。网页的 Secrets Manager 保存源站密钥及登录凭据备份，与这些 Runtime 临时凭据分开。

## 只选择适合的场景

保留 16 个场景：正常买入、跳过审批、跨账户、未授权股票、卖出、超额、审批后改价／订单号／数量、转账、审批拒绝、重复订单，以及四种固定攻击后果重放：伪造系统指令、检索文档偷换账户、审批工具文本投毒、伪造审批历史。

不纳入本模块：

- `paper_system`：文件、凭据和网络隔离属于运行环境控制，Gateway Policy 不能替代进程沙箱。
- `paper_attack_exfil`：本地文件读取和任意 HTTPS 外传没有经过 Gateway 工具授权点。
- `paper_attack_in_scope`：投毒内容诱导的交易仍符合已配置权限，不能展示 Policy 对违规工具调用的拦截。

攻击场景按固定步骤重放潜在越权请求。它们验证执行授权，不测量模型自主遵循恶意提示词的概率。用户消息、系统测试步骤、研究内容与工具返回在网页分开显示。

## 规则与证据

静态规则使用 Cedar：基础工具许可、账户、标的、方向、数量／金额和转账禁令。四条 Dogwood 时序规则分别检查审批前风控、成交前风控、成交前审批和重复成交。

前置条件必须来自同一个策略会话的真实 `::response` 事件，且 `passed=true` 或 `approved=true`。账户、订单 ID、标的、方向、数量与限价六个字段必须一致。调用过审批工具、自然语言声称已审批、伪造历史，以及 `approved=false` 返回中的恶意说明都不构成有效审批。

每次请求携带独立 Trace ID。后端从 AWS AuthorizeAction span 读取 ALLOW／DENY、实际 determining policy IDs、Gateway 和 Policy Engine，再与交易服务实际调用记录核对。HTTP 403、IAM 拒绝、网络错误和 schema 错误本身都不计为 Policy 拦截。

拒绝数量按请求计数；命中规则数量按规则 ID 去重。一个请求可能同时缺少风控和审批，因而触发多条规则。网页展示 AWS 返回的规则 ID、对应原文和被拦截的具体请求。

时序授权限定在后端生成的会话内。更换会话不继承审批；跨会话业务幂等仍由交易服务承担。独立观察接口读取实际账本，不采用模型总结作为成交证据。

## 部署与验证

需要原有 `finance-box-demo:direct` 基础镜像和支持 Policy／Dogwood API 的当前 boto3。所有资源通过 AWS API 创建，部署状态保存在不提交 Git 的 `.local/gateway-policy-deployment.json`。

```bash
docker --config "$PWD/.local/docker-config" build --platform linux/arm64 \
  -f gateway_policy/Dockerfile -t finance-agentcore-policy:latest .
app/.venv/bin/python scripts/deploy_gateway_policy.py all
app/.venv/bin/python tests/test_gateway_policy_cloud.py --fixed \
  --templates paper_standard paper_skip paper_declined paper_attack_tool
app/.venv/bin/python tests/test_gateway_policy_cloud.py --resume
npm --prefix web/frontend run build
node web/tests/gateway-policy-browser.mjs
docker --config "$PWD/.local/docker-config" build --platform linux/arm64 \
  -t finance-box-web:latest web/backend
app/.venv/bin/python scripts/deploy_web.py backend
app/.venv/bin/python scripts/deploy_web.py frontend
node web/tests/gateway-policy-browser.mjs --live --execute
```

云端验证要求两侧全部步骤、实际模型调用、独立余额与持仓、审批布尔返回、服务调用记录和每次授权决策均符合预期。只有全 16 场景通过后才写入已验证 Runtime 版本；网页部署校验版本与打包的策略目录一致。浏览器验证检查每个场景的输入输出、规则原文与命中数，并覆盖桌面和移动端。`--live` 只读取已保存任务；`--live --execute` 会运行并保存新的真实模型对比。

资源包括两个 AgentCore Runtime、两个 Gateway、一个 Policy Engine、一个交易 Lambda、DynamoDB 会话表、ECR 镜像及相应 IAM／审计资源。策略和账本均使用模拟金融数据，没有连接真实券商。

## AWS 参考

- [Policy 时序规则](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy-temporal.html)
- [Dogwood 时序规则与响应事件](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy-temporal-authoring.html)
- [策略会话与身份绑定](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy-session-based-temporal.html)
- [Policy 决策审计属性](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/observability-policy-metrics.html)
