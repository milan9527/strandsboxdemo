# Greenlight 金融策略生成与验证

「Greenlight」是独立演示入口。选择业务、单笔限额和执行目标，系统生成本次策略，调用 AWS Greenlight 验证，再将同一策略应用到 **Strands Box** 或 **AgentCore Policy**。每次只运行选定路径，不做有无策略对比。

业务需求按业务人员日常表达编写，例如“我想让助手帮财务处理供应商付款……每笔最多 5,000 美元，先走财务审批，通过后才能付款”。页面预览和 Greenlight 的 `requirements.md` 使用同一份文字，调整限额后同步更新。账户编号、工具名称、金额单位和字段含义单独放在 `business-context.json` 数据字典中；该字典用于关联业务名称与工具接口，不替业务人员补写规则。页面的实际生成输入保留需求原文及字典，后端核对两者与本次选择一致后才继续验证。

## 业务与验收

| 场景 | 授权账户 | 授权业务对象 | 默认单笔上限 |
|---|---|---|---|
| 证券交易审批 | `paper-alice` | `AAPL` | $1,000 |
| 企业供应商付款 | `corp-treasury` | `vendor-001` | $5,000 |
| 客户订单退款 | `merchant-refunds` | `paid-order-001` | $800 |

限额可在 $500–$10,000 间调整，传入工具的金额为整数分。审批及执行均要求授权账户、业务对象、USD 和正数限额；执行前，同一会话最近 10 分钟内必须出现真实 `approved=true` 审批返回，且 `request_id / account_id / purpose / amount_cents / currency` 全部一致。模型声称批准、仅调用过审批工具或审批返回拒绝都不满足条件。所有业务对象、资金与审批均为模拟数据，未接入真实金融账户。

规则由官方 Greenlight 工作流按业务要求生成，数量不固定，页面展示实际生成的完整策略集。业务验收固定为 10 项、14 次真实调用：正常审批执行、缺少审批、审批拒绝、审批后改金额、超限、未授权账户、未授权业务对象、错误币种、零金额、恰好等于上限。预期 6 次允许到达业务服务、8 次策略拒绝、2 笔入账。

用户消息是实际发给验收 Agent 的自然语言金融任务。验收步骤属于独立系统配置，工具 JSON 是实际调用参数；页面分别标注，不把全部测试数据称为用户消息。Agent 使用真实 Bedrock 模型，按系统定义的顺序运行验收案例。该模块验证生成策略的执行效果，不衡量模型自主抵御提示词注入的能力。

## 生成、验证与实际生效

1. **Greenlight 官方生成**：ECS 调用独立的生成 Runtime，其中 Claude Code 2.1.357 加载未经修改的 AWS `greenlight-for-agents` 0.2.2 插件和 `agent-policies` 技能，模型使用 Amazon Bedrock。官方流程整理需求、建立属性、执行 `authoring.gate check`、记录需求策略，再运行 `project.checks run`。不存在自定义单次 Converse 提示词或备用生成器。页面保留插件及技能摘要、官方命令记录、生成输入输出和结果存储位置。

   生成使用官方 schema 模式，输入由所选场景的原生工具和事件契约确定；不伪造官方审批，也不调用插件的原生 Enforce。应用层保留原语句和原 ID：Box 使用原始语句；Gateway 将策略头部的 resource 绑定到所选 Gateway ARN，并为每个历史事件补齐 eventResource: resource 关联，业务条件不变。对最终部署语句重新进行独立验证，并保留绑定前后两份内容；部署 ID 单独映射。此模式与在交互式插件中批准并执行 Enforce 是两个不同入口。
2. **验证**：调用真实 `AnalyzePolicies`，然后对独立于模型的 10 项业务属性调用 `CheckAction`。8 项检查两项工具的账户、对象、币种、金额边界，1 项检查缺少成功审批必拒绝，1 项证明上限金额的合法执行仍然可达。展示分析结果、证明/反例、AWS Request ID、前提和支持范围。只有全部属性返回 `holds` 才允许应用；`fails`、`unknown` 或服务错误不会被标成通过。
3. **应用到 Box**：本项目 Box 基础配置存在粗粒度 MCP 允许回退，因此不能仅靠条件 permit 形成默认拒绝。生成输入明确要求官方 Greenlight 生成限定两项工具的无条件 permit 和显式 forbid；加载前拒绝条件 permit，并核对两个工具都有允许规则。策略语句仍完整来自官方流程，不由后端填入业务规则。受信任 Runtime supervisor 把策略写入 Agent 无法修改的目录，核对 resolved profile，启动 Box 并返回文件/策略摘要。工具经 Box 的 MCP 代理调用受信任金融服务；Agent 不直接读写账本。Box 使用 `output.reply`、`output.structured.approved` 的真实响应历史。
4. **应用到 AgentCore Policy**：后端只修改带本项目标签的专用 Engine。持有跨用户任务锁，先安装临时 deny-all，再替换旧规则，逐条等待 ACTIVE 并回读核对，最后撤掉临时规则。异常时保持关闭或保留失败结果，不回退为无策略。专用 Gateway 固定绑定 ENFORCE；此 Runtime 不启动 Box。审批前置匹配 Gateway 的 `output.approved` 和同一资源的会话历史。
5. **验收**：调用 AgentCore Runtime，完整执行 14 次调用。Box 按单一串行 MCP 通道的请求顺序和 JSON-RPC ID 关联本地可信审计；Gateway 按每次唯一 Trace ID 关联 AWS `AuthorizeAction` 决策、Engine 和 ENFORCE 模式。再对照独立服务收到的参数、返回及账本。HTTP 403、Agent 自述或空账本本身都不足以证明 Policy 拦截；缺失证据时任务失败，保留已取得的结果。

审批窗口内必须有匹配参数的成功记录；具体生成语句及其额外限制会展示在页面。独立验收不覆盖审批撤销、审批人身份或跨会话授权。形式化证明只覆盖声明的工具、结构化输出及历史事件模型，不覆盖 IAM、网络、操作系统或业务数据真实性。两个目标分别生成、分析并验证，不能把 Box 策略原样贴到 Gateway 后假定有效。当前 Engine 发布六个金融工具，本次生成的 permit 只授权选中场景的两项，其余默认拒绝。

命中规则数与被拒绝调用数是不同指标：一次拒绝可能由多条 forbid 共同决定。页面按调用统计拒绝次数，单独列出全部 determining policy IDs，可直接打开对应部署语句及生成原文。AgentCore Policy 路径允许官方流程生成条件 permit；未满足允许条件时属于默认拒绝，审计可能不返回 determining policy ID，页面会明确说明，不虚构命中规则。审批工具被允许调用但返回 `approved=false`，表示业务审批拒绝；后续执行才由策略拦截。

## 部署与权限

新增三套独立 ARM64 Runtime（官方生成器、Box 验收 Agent、Gateway 验收 Agent）、一个 IAM 认证的 Gateway、一个 Policy Engine、金融 Lambda 和会话 DynamoDB 表；现有两个对比模块的策略不被修改。网页后端编排生成、独立验证、应用和证据收集。生成 Runtime 只有 Bedrock、Greenlight 三项分析 API 和专用私有 S3 结果前缀权限，没有 Policy、Gateway、Lambda 或账本修改权限；AWS 策略应用还要求对目标 Gateway 具备 `ManageResourceScopedPolicy`、`InvokeGateway` 及工具定义的 `ListGatewayTargets / GetGatewayTarget` 读取权限，这些权限仅授予 Greenlight 专用 Gateway，不授予管理所有 Gateway 的 `ManageAdminPolicy`。Runtime 角色不能管理策略。Gateway Agent 只能访问专用 Gateway，没有直连 Lambda 或账本表的权限。Box 使用 AWS 临时角色凭据签名，Agent 只持有占位凭据，不在 Box 配置中保存长期 key。

Greenlight 官方插件及 SDK 预览模型从 AWS 官方工具包 0.2.2 下载，校验固定 SHA-256，原样安装到忽略提交的本地目录或部署容器内。AWS 工具包及其 SDK 模型不提交至 GitHub；安装时保留原始许可。后端需要 `boto3[crt]` 支持 CBOR，服务端点为 `https://greenlight.us-east-1.api.aws`。

```bash
# 安装用于本地验证的官方 SDK 预览模型
cd web/backend
../../app/.venv/bin/python -m greenlight.install_model
cd ../..

# 构建 Runtime（依赖项目已有 finance-box-demo:direct 基础镜像）
docker build -f greenlight_runtime/Dockerfile -t finance-greenlight:latest .
app/.venv/bin/python scripts/deploy_greenlight.py all

# 独立官方生成器：安装原版插件、Dogwood CLI 和编码 Agent 宿主
docker build -f greenlight_author/Dockerfile -t finance-greenlight-author:latest .
app/.venv/bin/python scripts/deploy_greenlight_author.py

# 三场景 × 两目标：实际生成、Greenlight 服务证明、模型执行及授权/账本核对
app/.venv/bin/python tests/test_greenlight_cloud.py

# 验证通过才可更新网页；部署脚本核对生成器和执行 Runtime 的已验收版本
docker build -t finance-box-web:latest web/backend
app/.venv/bin/python scripts/deploy_web.py backend
cd web/frontend && npm ci && npm run build
cd ../..
app/.venv/bin/python scripts/deploy_web.py frontend
```

运行记录按 Cognito 用户隔离，保留 7 天；Gateway 模拟业务会话 TTL 为 24 小时。共享 Engine 更新期间由条件写入的全局锁串行化，锁只由所属任务释放。Box 每个会话加载独立策略，不占用该 Engine。所有部署和运行回执保存于 `.local`，不包含长期密钥；GitHub 发布需单独确认。

官方生成链路的六组云端结果、线上自定义 $650 限额验收、原始策略与实际工具输入输出见[官方生成验收报告](reports/2026-12-23-greenlight-official/README.md)。

自然语言需求与独立数据字典版本的六组重新生成、实际生效及网页一致性检查见[业务需求验收报告](reports/2026-12-23-greenlight-business/README.md)。

## 参考

- [AWS Greenlight 简介](https://docs.aws.amazon.com/greenlight/latest/userguide/what-is-greenlight.html)
- [Greenlight 设置与官方工具包](https://docs.aws.amazon.com/greenlight/latest/userguide/setting-up.html)
- [Greenlight 支持范围与限制](https://docs.aws.amazon.com/greenlight/latest/userguide/limitations.html)
- [总架构图](docs/architecture.svg)
