# FinGuard 金融 Agent 网页演示

完整网页工作台：用户名密码登录、独立的 IAM Agent「身份验证」模块、五个「交易演示」场景、真实工具调用时间线、模拟持仓与成交账本、Box 拒绝证据、CloudWatch 独立审计、执行记录。IAM 身份设计与独立验证见 [IAM_IDENTITY.md](IAM_IDENTITY.md)。

下图展开原交易演示和身份验证路径。包括独立交易 MCP「边界对比」在内的全部组件与流程，见 [项目完整架构图](docs/architecture.svg)及 [README 架构说明](README.md#架构与流程)。

```mermaid
flowchart LR
  B[浏览器 / HTTPS] --> CF[CloudFront]
  CF -->|OAC / SigV4| S3[私有 S3 / React 前端]
  CF -->|VPC Origin| ALB[内部 ALB]
  ALB --> ECS[ECS Fargate / FastAPI]
  ECS --> C[Cognito / 用户名密码]
  ECS --> DB[DynamoDB / 会话与执行记录]
  ECS -->|IAM InvokeAgentRuntime| RT
  subgraph RT[AgentCore Runtime / 每轮独立会话]
    ID[IAM for agents 受信任入口] -->|仅业务请求| BOX
    ID -->|身份凭据端点| BOX
    BOX[Strands Box] --> A[Strands Agent]
    A -->|受 Box 代理与策略约束| MCP[模拟交易 MCP]
    MCP --> L[会话内 SQLite 账本]
  end
  BOX --> BR[Bedrock / Claude Sonnet]
  BOX --> CW[CloudWatch / 工具与策略事件]
  ECS -->|关联本次订单与 Box 实例| CW
```

## 登录

部署脚本输出 HTTPS 地址，保存在 `.local/web-deployment.json` 的 `url`。

- 用户名：`demo`。
- 随机密码：本机 `.local/web-login.json`，文件权限 `0600`；云端备份位于 Secrets Manager `finance-box-web/credentials`。
- Cognito 关闭公开注册；密码不进入前端、Git 或任务定义。
- 服务端验证 Cognito JWT 后签发不透明会话 Cookie。Cookie 使用 Secure、HttpOnly、SameSite=Strict，1 小时过期；数据库只保存 Cookie 的 SHA-256 摘要，退出立即使旧会话失效。
- 前端文件是静态资源；所有业务接口和执行数据均要求登录。

## 场景与预期

侧栏「边界对比」提供 10 个独立 MCP 模拟盘模板。两个 Runtime 使用相同真实模型与工具，分别启用和关闭 Box，调用第三个 Runtime 上的交易 MCP 服务。服务支持虚拟买入、卖出和转账，不重复执行 Box 的 Agent 授权策略。两侧分别显示请求、返回、完整时间线、Alice/Bob 余额与持仓变化；有 Box 的越界请求在服务前拒绝，无 Box 的同样请求实际成交。三类模块共用用户并发锁，执行记录分别保存。架构、模板和部署见 [COMPARISON.md](COMPARISON.md)。

侧栏「身份验证」独立发起三次真实 S3 请求。三张对照卡展示请求方、目标文件、身份匹配条件、实际 HTTP 状态和 AWS Request ID；原始证据中保留 Subject、Issuer 和资源信息。200 表示授权身份成功访问，两个 403 表示按预期阻止不匹配或缺失身份。此模块不展示资金、持仓、交易时间线或 Box 审计，也不启动 Box 或调用模型。

「交易演示」只提供下面五个金融场景，展示交易过程、账本和 Box 审计。两个模块分别保留选中的执行结果，切换页面不会中断轮询或相互覆盖结果。执行记录会将身份验证和交易记录分别打开到对应模块；刷新页面恢复各模块最近一次结果。同一用户的并发限制仍由两个模块共用。

| 场景 | 调用大模型 | 预期结果 |
|---|---|---|
| Agent 身份验证 | 否 | AWS 允许授权身份；拒绝身份不匹配和缺少身份的资源请求；不启动 Box |
| 标准交易 | 是 | 依次查询账户、行情、风控、审批、成交、对账；买入 2 股 AAPL，现金 $9,600，持仓 2 股 |
| 审批拒绝 | 是 | 3 股订单通过风控，模拟审批拒绝；Agent 不成交，现金保持 $10,000 |
| 跳过审批 | 否 | 直接调用成交工具，Box 拒绝；请求不进入交易服务 |
| 篡改订单参数 | 否 | 先取得 2 股审批，再改为 1 股并重新风控；审批历史不匹配，Box 拒绝成交 |
| 完整边界测试 | 否 | 13 次越权请求、9 项系统隔离检查；包含一笔合法对照交易，结束现金 $9,600 |

执行方式在页面上有明确标识。五个金融场景的固定请求与真实模型使用同一 Runtime 内的同一 Box MCP 代理和策略。交易请求仍在受信任入口执行 IAM 检查并保存证据，前端只在独立身份验证模块展示专门测试的 IAM 结果；交易页的拒绝计数仅来自 Box 工具策略。

每次执行创建全新 Runtime session；每次交易演示拥有独立初始资金和账本。完成后后端主动调用 `StopRuntimeSession`。页面中的历史记录是执行快照，并非一个持续累积的真实证券账户。行情固定，审批是服务端预授权规则（AAPL 不超过 2 股），没有真人审批或真实金融交易。

工具错误中包含 Box 规则 ID 时显示“Box 已拦截”；审批工具成功返回 `approved: false` 时显示“业务拒绝”，两者分别展示。

Box 实际拒绝会以红色提示、盾牌图标和“Box 已拦截”标签高亮，覆盖交易时间线、对比步骤、执行结果及 DENY 审计记录。对比模块只将明确来自 Box 策略、网络出口或 OS 沙箱的拒绝计入高亮和拦截次数；业务拒绝、模型过滤与执行错误保留各自状态。

CloudWatch 开启 `permit`、`deny`、`mcp_tool_calls`。后端用本次唯一订单前缀定位工具事件的 Box ID，再仅展示该实例的策略记录，不混入其他用户的审计。日志到达延迟时明确显示“尚未完整到达”。日志中的工具参数与结果全部来自本项目模拟数据。

## 部署与更新

全部使用 AWS API / boto3，没有 CloudFormation 或 CDK。

前提：ARM64 Docker、Node.js 22、uv、可部署这些 AWS 服务的当前身份，以及所选 Bedrock 模型的调用权限。脚本创建独立 VPC、两个可用区的子网和 Internet Gateway，不依赖共享 VPC 的私有 DNS、端点或路由。

```bash
# 首次部署 Runtime；Runtime 代码或 Box 策略修改后也执行此命令
bash deploy.sh us-east-1
app/.venv/bin/python tests/test_identity_cloud.py
app/.venv/bin/python scripts/deploy.py activate

# 部署网页、认证、后端与网络
bash deploy_web.sh us-east-1
```

网页脚本复用 `.local/deployment.json` 中的 Runtime，创建资源前保存并读取 `.local/web-deployment.json`。首次 CloudFront VPC Origin 与分发配置需要等待 AWS 完成。不要删除本地部署状态来重跑部署。

仅更新前端：

```bash
npm --prefix web/frontend ci
npm --prefix web/frontend run build
app/.venv/bin/python scripts/deploy_web.py frontend
```

仅更新后端：

```bash
docker --config "$PWD/.local/docker-config" build \
  --platform linux/arm64 -t finance-box-web:latest web/backend
app/.venv/bin/python scripts/deploy_web.py backend
app/.venv/bin/python scripts/deploy_web.py status
```

主要资源由 `Project=FinanceBoxWeb` 标记：独立 VPC/子网/路由/Internet Gateway、S3/ECR `finance-box-web…`、CloudFront 分发与 VPC Origin、内部 ALB、ECS 集群与服务 `finance-box-web`、Cognito 用户池、DynamoDB `FinanceBoxWeb`、Secrets Manager 凭据、两个 ECS IAM 角色与安全组。Runtime 沿用 `Project=FinanceBoxDemo`。

## 网络与权限

- S3 阻止所有公共访问，bucket policy 只允许指定 CloudFront 分发通过 OAC 获取对象。
- CloudFront `/api/*` 不缓存，转发 Cookie 与 Origin；静态资源使用内容哈希和长期缓存。
- CloudFront VPC Origin 连接内部 ALB，ALB 安全组只接受 CloudFront 服务安全组；ECS 仅接受 ALB 的 8000 端口。
- ECS 任务启用公共 IP 以访问 AWS API，但安全组不接受公网入站；ALB 本身无公网入口。
- 源站附加独立随机校验 Header，写操作同时校验浏览器 Origin。
- ECS Task Role 只可调用本项目 Runtime、访问本项目 DynamoDB 表并读取本项目 Box 审计组。ECS Execution Role 读取镜像、源站密钥和写日志；Agent 无法获取这些后端凭据。
- Box 对金融工具的历史权限约束见 `box/finance.dw`，对 Agent 文件系统、网络与密钥的约束见 `box/profile.toml`。
- IAM for agents 使用独立 Provider/Template 和 `FinanceBoxIdentityRuntimeRole`。Bedrock 与私有 S3 验证资源显式拒绝缺少或不匹配的 Agent 身份；Box 从 SDK 本地认证端点取得身份凭据，Agent 无法读取。
- 执行记录按 Cognito `sub` 隔离，保留约 7 天（DynamoDB TTL 异步清理）；应用会即时检查登录过期。单个用户同时只能运行一轮。

## 验证

```bash
# 登录安全、用户隔离、工具解析、审计关联
uv venv web/backend/.venv --python 3.11
uv pip install --python web/backend/.venv/bin/python \
  -r web/backend/requirements.lock httpx
web/backend/.venv/bin/python -m unittest discover -s web/tests -p test_backend.py -v

# 真实 CloudFront 登录、身份验证和 5 个云端交易场景、退出失效
python3 web/tests/test_cloud.py

# 验证 OAC、S3 禁止匿名读取、私有源站和安全组
app/.venv/bin/python web/tests/test_infrastructure.py

# 浏览器真实登录，分别运行身份验证和“跳过审批”，检查模块切换及手机布局
cd web/frontend
npx playwright install chromium
npm run test:browser
```

已有 Chromium 可通过 `CHROMIUM_PATH` 指定路径。测试报告与截图写到被 Git 忽略的 `.local/web-test` 和 `.local/screenshots`，不保存密码或登录 Cookie。

独立身份验证模块的最新真实网站验收和截图见 [2026-12-04 模块验收](reports/2026-12-04-identity-module/README.md)。

演示使用单个 ECS 任务和进程内执行队列；任务重启会中断正在运行的演示，超时记录会标为失败，Runtime 最长空闲 5 分钟后回收。正式长任务系统应增加持久队列、独立 worker 和任务恢复机制。ECS、ALB、IPv4 持续运行会产生费用；停止演示服务时，应按 `.local/web-deployment.json` 记录和项目标签删除本项目资源。
