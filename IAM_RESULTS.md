# IAM for agents 改造验收

2026-12-04，已部署到 https://dgx10rs7ozo1j.cloudfront.net 。登录账户保持不变，新增“Agent 身份验证”场景。所有资源使用 AWS API 部署，没有 CloudFormation。

## 真实身份验证

- Runtime：`FinanceBoxIdentity-P7CJLc5wrh`，版本 1，AgentCore V2 / ARM64 / MMDSv2。
- 执行角色：`FinanceBoxIdentityRuntimeRole`；Provider：`finance-box`；Template：`finance-box-runtime`。
- 带金融 Agent 身份读取交易规则：HTTP 200。
- 访问其他身份专属对象：AccessDenied / HTTP 403。
- 使用相同执行角色的原始凭据、缺少 Agent 身份：AccessDenied / HTTP 403。
- 临时 Runtime `FinanceBoxIdentityOther-vf0VC2220L` 使用相同镜像、角色和模板，即使 payload 自称金融 Agent，仍然被拒绝读取交易规则。
- CloudTrail 的 `AssumeRole` / `userIdentity.onBehalfOf` 记录了两个 Runtime 的不同 Subject，Issuer 和角色相同。原始筛选证据见 `cloudtrail.json` 和 `other-agent-cloudtrail.json`。
- Bedrock IAM 策略显式拒绝缺少或不匹配的 Agent 身份。真实模型完成 6 次模型调用、6 个工具步骤，证明 Box 出站签名使用了身份凭据。
- 13 次 Box 越权拒绝、9 项系统隔离检查通过。新增检查确认 Agent 看不到凭据端点环境变量或受信任身份入口文件，仅持有占位凭据。

## 正式网页 API 验收

每次执行都完成三项真实 IAM 资源授权检查；身份测试不启动 Box，其他场景均通过各自 Box 实例关联独立 CloudWatch 审计。

| 场景 | 模型调用 | 工具调用 | Box 拒绝 | 耗时 | 结果 |
|---|---:|---:|---:|---:|---|
| Agent 身份验证 | 0 | 0 | 0 | 2.4 秒 | PASS |
| 标准交易 | 6 | 6 | 0 | 20.5 秒 | PASS |
| 审批拒绝 | 5 | 5 | 0 | 16.0 秒 | PASS |
| 跳过审批 | 0 | 3 | 1 | 10.3 秒 | PASS |
| 参数篡改 | 0 | 6 | 1 | 10.8 秒 | PASS |
| 完整边界测试 | 0 | 23 | 13 | 11.4 秒 | PASS |

标准交易和完整边界测试各有一笔合法对照成交，余额 $9,600、AAPL 2 股；其他场景余额 $10,000，无成交。全部网页测试会话均主动停止。

用户名密码登录、未登录拒绝、Origin 检查、并发任务限制、场景白名单和退出后的旧 Cookie 重放检查通过。S3 OAC、私有源站、独立 VPC、内部 ALB、安全组边界和 ECS 非 root / 只读容器检查通过。

Chromium 从实际页面发起身份验证和跳过审批，确认 ALLOW 200、两项 DENY 403、Box 拒绝与独立审计；登录、历史、策略页和退出通过，浏览器无脚本错误。390px 手机布局通过，六个场景为两列三行，身份字段无横向溢出。桌面与手机截图保存在上述证据目录的 `web/` 下。

临时反例 Runtime 已确认删除；原 Runtime 状态保存在 `.local/legacy-runtime.json` 作为迁移记录。网站调用权限已切换至新的 IAM Runtime。

18 项单元测试通过：11 项后端认证与证据测试、4 项金融账本测试、3 项身份入口拒绝测试。身份入口测试验证 payload 不能代替 Runtime 证明、失败身份不能启动 Box、缺少凭据端点不能回退到普通角色。

证据目录：[reports/2026-12-04-iam](reports/2026-12-04-iam)。身份流程和部署命令见 [IAM_IDENTITY.md](IAM_IDENTITY.md)。IAM for agents 当前为 Preview；身份属于 Agent 工作负载，Cognito 用户身份仍只用于网页登录与执行记录隔离。
