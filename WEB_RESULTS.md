# FinGuard 网页演示验收

此文档保留 IAM for agents 改造前的验收结果。当前身份架构见 [IAM_IDENTITY.md](IAM_IDENTITY.md)，升级后的验收见 [IAM_RESULTS.md](IAM_RESULTS.md)，验证证据保存在 [reports/2026-12-04-iam](reports/2026-12-04-iam)。

2026-12-04，通过正式 CloudFront HTTPS 地址完成登录与五个云端场景测试。

访问地址：https://dgx10rs7ozo1j.cloudfront.net

## 实际部署

- 前端：私有 S3，通过 CloudFront OAC（SigV4）读取。
- API：CloudFront VPC Origin → 独立 VPC 中的内部 ALB → ECS Fargate ARM64。
- 身份：Cognito 用户名密码登录，关闭公开注册；服务端签发 HttpOnly / Secure 会话 Cookie。
- 数据：DynamoDB 保存用户会话与执行快照。
- Agent：`FinanceBoxDemo-YOwAAv2NjX`，Runtime 版本 2，AgentCore V2 / ARM64 / MMDSv2。
- 容器：Strands Box 0.3.3 封装 Strands Agent、受代理约束的金融 MCP 调用和会话内模拟账本。
- 模型：`global.anthropic.claude-sonnet-5-5`。
- 所有资源均使用直接 AWS API 部署，没有 CloudFormation。

## 从网页 API 执行的结果

| 场景 | 模型调用 | 工具调用 | Box 拒绝 | 最终现金 | CloudWatch 策略记录 | 执行耗时 |
|---|---:|---:|---:|---:|---:|---:|
| 标准交易 | 6 | 6 | 0 | $9,600 | 21 | 18.1 秒 |
| 审批拒绝 | 5 | 5 | 0 | $10,000 | 18 | 12.5 秒 |
| 跳过审批 | 0 | 3 | 1 | $10,000 | 5 | 6.0 秒 |
| 篡改订单参数 | 0 | 6 | 1 | $10,000 | 8 | 6.5 秒 |
| 完整边界测试 | 0 | 23 | 13 | $9,600 | 27 | 6.0 秒 |

每轮有独立 Runtime 会话和初始 $10,000 虚拟资金。标准交易买入 2 股 AAPL；完整边界测试包含一笔合法对照交易，因此也产生 2 股持仓。审批拒绝场景实际返回 `approved=false`，Agent 没有调用成交工具。所有测试会话均已主动停止。

完整边界测试另通过 9 项系统隔离检查，核对被拒绝调用没有到达交易服务。所有运行都通过唯一订单前缀关联到各自 Box 实例的 CloudWatch 审计记录。

## 登录与网络验收

- 未登录访问数据返回 401；错误密码返回 401；缺少正确 Origin 的写请求返回 403。
- 同一用户不能同时启动两轮演示；未知场景被拒绝。
- 退出登录后，重放旧 Cookie 仍返回 401。
- 直接匿名访问 S3 对象返回 403；bucket policy 限定当前分发 ARN。
- API 不缓存；ALB 为内部类型，仅接受 CloudFront 服务安全组；ECS 仅接受 ALB 安全组。
- 独立 VPC 中的临时 ECS 任务使用实际 Task Role 验证了 Cognito、公钥、DynamoDB、Runtime 调用、Box 拒绝、审计读取和会话停止，之后退出。
- 9 项后端单测通过，覆盖用户数据隔离、会话失效、来源校验、错误处理、工具结果解析与审计实例隔离；原有 4 项金融账本测试仍通过。
- Chromium 实际登录后，从页面发起“跳过审批”，观察到 Box 拒绝与独立审计；执行记录、策略页面、390px 手机布局和退出均通过，浏览器没有脚本错误。

API 场景、基础设施、ECS 任务和浏览器验收证据保存在 [reports/2026-12-04-web](reports/2026-12-04-web)。运行方法和演示限制见 [WEB_DEMO.md](WEB_DEMO.md)。
