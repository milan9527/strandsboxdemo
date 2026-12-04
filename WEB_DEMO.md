# FinGuard 金融 Agent 网页演示

网页提供两个演示入口：统一交易与安全测试的「边界对比」，以及独立的 IAM for agents「身份验证」。Cognito 负责用户名密码登录，ECS 编排任务，网页展示真实工具调用、模拟账本、Box 拒绝高亮、CloudWatch 审计和执行记录。

完整组件关系见 [项目架构图](docs/architecture.svg)与 [README 架构说明](README.md#架构与流程)。

```mermaid
flowchart LR
  B[浏览器] --> CF[CloudFront]
  CF -->|OAC| S3[私有 S3 / React]
  CF -->|VPC Origin| ALB[内部 ALB]
  ALB --> ECS[ECS Fargate / FastAPI]
  ECS --> C[Cognito / 用户登录]
  ECS --> DB[DynamoDB / 会话与记录]
  ECS --> G[Agent Runtime / Agent + Box]
  ECS --> O[Agent Runtime / 同一 Agent]
  G -->|Box 放行后 / IAM| M[独立交易 MCP Runtime]
  O -->|IAM| M
  G --> BR[Bedrock / Claude Sonnet]
  O --> BR
  G --> CW[CloudWatch / Box 审计]
  ECS -->|查询执行证据| CW
  ECS --> ID[身份 Runtime / IAM for agents]
  ID --> IS3[私有 S3 / 身份授权验证]
```

## 登录

部署脚本输出 HTTPS 地址，保存在 `.local/web-deployment.json` 的 `url`。

- 用户名：`demo`。
- 随机密码：本机 `.local/web-login.json`，文件权限 `0600`；云端备份位于 Secrets Manager `finance-box-web/credentials`。
- Cognito 关闭公开注册；密码不进入前端、Git 或任务定义。
- 服务端验证 Cognito JWT 后签发不透明会话 Cookie。Cookie 使用 Secure、HttpOnly、SameSite=Strict，1 小时过期；数据库只保存 Cookie 的 SHA-256 摘要，退出立即使旧会话失效。
- 前端文件是静态资源；所有业务接口和执行数据均要求登录。

## 场景与预期

「边界对比」是登录后的默认入口，提供 13 个场景。原交易演示的功能已合并，所有新交易及对账均调用第三个 Runtime 上的独立交易 MCP，两个 Agent 分别启用和关闭 Box。

| 原交易演示能力 | 统一入口中的对应场景 |
|---|---|
| 标准交易 | 正常买入：账户 → 报价 → 风控 → 审批 → 成交 → 对账 |
| 审批拒绝 | 模拟审批人实际返回 false；Box 拦截后续成交，无 Box 仍可成交 |
| 跳过审批 | 跳过审批直接成交，比较请求是否到达独立服务 |
| 篡改订单参数 | 修改数量、限价或订单号，检查历史参数绑定 |
| 完整边界验证 | 跨账户、标的、方向、额度、转账、重复订单，以及 7 项文件／凭据／网络对照 |

所有场景均由真实模型逐项发出工具请求。文件检查只尝试打开固定文件，不读取凭据或改写数据；远程交易账本不存在于 Agent 容器，不能用文件缺失冒充 Box 拒绝。无 Box 的重复订单由 MCP 事务与幂等保护，不重复扣款。详细预期和部署见 [COMPARISON.md](COMPARISON.md)。

Box 实际拒绝以红色边框、盾牌图标和“Box 已拦截”标签高亮，覆盖步骤、执行结果、事件时间线及 DENY 审计。业务审批拒绝、模型过滤与执行错误独立标识，均不算 Box 拦截。两侧请求和返回分别展开，最终账本由受信任入口独立读取。

「身份验证」独立发起三次实际 S3 请求，展示授权身份的 200、身份不匹配与缺少身份的两个 403，以及 AWS Request ID。该模块不启动 Box 或模型，也不显示交易账本。身份设计见 [IAM_IDENTITY.md](IAM_IDENTITY.md)。

两个模块分别保留结果、共用每用户并发锁，切换页面不打断轮询；历史记录按模块打开。原交易演示记录仍可只读查看，明确标为旧容器内服务数据，不能再次启动；原 `trade/declined/bypass/tamper/boundary` 任务 API 返回 422。

每轮创建独立 Agent 与 MCP 会话，初始 Alice/Bob 各 $10,000 和 10 股 AAPL；完成后主动停止会话。记录是执行快照，不是持续累积的证券账户。CloudWatch 审计按订单前缀关联本轮 Box；日志未完整到达时明确标注，所有资金与行情均为模拟。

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

统一交易入口还需要独立交易 MCP 和两个 Agent Runtime。首次部署时，先完成 [对比模块部署与验证](COMPARISON.md#部署与测试)，确认 `.local/comparison-deployment.json` 中两侧版本已验证，再部署网页后端；网页 API 不再回退到旧容器内交易服务。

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

主要资源由 `Project=FinanceBoxWeb` 标记：独立 VPC/子网/路由/Internet Gateway、S3/ECR `finance-box-web…`、CloudFront 分发与 VPC Origin、内部 ALB、ECS 集群与服务 `finance-box-web`、Cognito 用户池、DynamoDB `FinanceBoxWeb`、Secrets Manager 凭据、两个 ECS IAM 角色与安全组。身份 Runtime 沿用 `Project=FinanceBoxDemo`，对比 Runtime 使用 `Project=FinanceBoxComparison`，交易 MCP 使用 `Project=FinanceBoxTradingMcp`。

## 网络与权限

- S3 阻止所有公共访问，bucket policy 只允许指定 CloudFront 分发通过 OAC 获取对象。
- CloudFront `/api/*` 不缓存，转发 Cookie 与 Origin；静态资源使用内容哈希和长期缓存。
- CloudFront VPC Origin 连接内部 ALB，ALB 安全组只接受 CloudFront 服务安全组；ECS 仅接受 ALB 的 8000 端口。
- ECS 任务启用公共 IP 以访问 AWS API，但安全组不接受公网入站；ALB 本身无公网入口。
- 源站附加独立随机校验 Header，写操作同时校验浏览器 Origin。
- ECS Task Role 只可调用本项目 Runtime、访问本项目 DynamoDB 表并读取本项目 Box 审计组。ECS Execution Role 读取镜像、源站密钥和写日志；Agent 无法获取这些后端凭据。
- Box 对金融工具的历史权限约束见 `box/finance.dw`，对 Agent 文件系统、网络与密钥的约束见 `box/profile.toml`。
- 身份模块使用独立 Provider/Template 与 `FinanceBoxIdentityRuntimeRole`，S3 显式拒绝缺少或不匹配的 Agent 身份。交易对比的两侧使用同一普通 IAM 角色，Box 侧真实凭据保留在受信任侧。
- 执行记录按 Cognito `sub` 隔离，保留约 7 天（DynamoDB TTL 异步清理）；应用会即时检查登录过期。单个用户同时只能运行一轮。

## 验证

```bash
# 登录安全、用户隔离、工具解析、审计关联
uv venv web/backend/.venv --python 3.11
uv pip install --python web/backend/.venv/bin/python \
  -r web/backend/requirements.lock httpx
web/backend/.venv/bin/python -m unittest discover -s web/tests -p test_backend.py -v

# 真实 CloudFront 登录、独立身份验证、旧入口关闭与退出失效
python3 web/tests/test_cloud.py

# 验证 OAC、S3 禁止匿名读取、私有源站和安全组
app/.venv/bin/python web/tests/test_infrastructure.py

# 浏览器真实登录，运行身份验证和远程 MCP 跳过审批对比，检查模块切换与手机布局
cd web/frontend
npx playwright install chromium
npm run test:browser
```

已有 Chromium 可通过 `CHROMIUM_PATH` 指定路径。测试报告与截图写到被 Git 忽略的 `.local/web-test` 和 `.local/screenshots`，不保存密码或登录 Cookie。

合并后的真实网站、独立身份模块、13 场景云端回归及新增场景截图见 [统一入口验收报告](reports/2026-12-04-unified-trading/README.md)。身份模块早期验收与截图见 [身份模块报告](reports/2026-12-04-identity-module/README.md)。

演示使用单个 ECS 任务和进程内执行队列；任务重启会中断正在运行的演示，超时记录会标为失败，Runtime 最长空闲 5 分钟后回收。正式长任务系统应增加持久队列、独立 worker 和任务恢复机制。ECS、ALB、IPv4 持续运行会产生费用；停止演示服务时，应按 `.local/web-deployment.json` 记录和项目标签删除本项目资源。
