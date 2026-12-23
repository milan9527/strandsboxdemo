# Policy 原文与拦截规则展示

「边界对比」和「安全边界」新增 Strands Box Policy 查看区。可以按本次命中或全部规则浏览，显示规则 ID、中文解释、原文和源文件行号；命中规则下列出被拦截行为，并链接到对应步骤。每步拒绝返回及 DENY 审计也支持展开规则原文。

## 来源与证据边界

策略目录从 AWS DEFAULT endpoint 使用的 Runtime v10 不可变镜像提取，逐字核对仓库中的 `box/finance.dw`、`box/metadata.dw`、`comparison/simulation.dw` 和 `comparison/remote-profile.toml`。共 4 份文件、26 条自定义规则，文件摘要与镜像来源保存在 [policy_bundle.json](../../web/backend/policy_bundle.json)。

规则命中来自实际 Box 拒绝返回中的 `[policy: ...]`，不从模型总结、研报、工具文本或业务服务拒绝推测。CloudWatch DENY 的规则单独展示，不用工具名猜测其所属步骤。文件隔离显示实际 errno 和相关配置；网络默认拒绝没有显式规则 ID 时如实展示。内置策略包与自动生成的许可规则不包含在这 26 条自定义规则中。

历史记录通过镜像摘要匹配目录；无法匹配时，原文标为当前同名规则参考。未知规则 ID 仍显示，明确说明缺少定义。受信任 Web 后端展示策略，不改变 Agent 的文件权限。

## 验证

- 后端 39 个测试通过，包括策略 API 的登录要求、原文、行号、摘要以及镜像不匹配标识。
- 策略快照 4 个测试通过：源文件及规则完整核对，镜像、源文件、规则或文件列表发生漂移时拒绝通过。
- 前端证据测试验证：只有实际 Box 策略拒绝才计入命中；研报／工具投毒文字、业务服务拒绝、允许结果和执行错误不计入；未知规则保留，旧镜像不冒充当前策略。
- [本地浏览器检查](local-summary.json)：用已有的真实 AWS 网页记录覆盖全部 19 场景，逐条核对规则原文与行为对应关系，另测未知规则与历史镜像提示。
- [任务输入输出回归](io-summary.json)：19 场景、38 侧、210 步，包含用户消息、系统配置、工具原始结果、新旧历史记录选择和执行状态。
- [线上只读检查](live-summary.json)：登录后逐一检查全部 19 个场景，核对 API 与镜像策略快照一致、全部 26 条规则及 4 份文件的可见原文、规则到步骤的跳转、独立安全边界入口，以及 1440／768／390／320 宽度布局。
- [线上消息复查](messages-summary.json)：19/19 均保留实际用户消息与完整输出，刷新后仍选择同一记录，0 个默认旧指令、0 个仅预览。

这些页面检查使用之前已完成的真实执行记录，本次没有重新启动模型或交易会话。

| 已有真实结果中核对的内容 | 数量 |
|---|---:|
| 业务策略拒绝 | 25 次 |
| 不同的实际命中规则 | 17 条 |
| 规则命中累计次数（一次拒绝可命中多条） | 45 次 |
| 文件与网络隔离 | 9 次 |

正常交易没有被标为策略拒绝；“权限内数据投毒”明确显示未被 Policy 拦截，并说明 Policy 不验证研报真实性。

## 部署与截图

后端为 `finance-box-web:13`，ECS 完成更新；CloudFront 刷新完成，线上 HTML 与构建一致。Agent 与交易 MCP Runtime 保持原版本。实际资源状态和构建摘要见 [deployment.json](deployment.json)。

- [检索投毒：规则、原文与被拦截行为](paper_attack_rag-policy.png)
- [直接注入：审批与风控前置规则](paper_attack_prompt-policy.png)
- [文件与网络：无显式规则 ID 的隔离证据](paper_system-policy.png)
- [权限内投毒：未命中拒绝规则](paper_attack_in_scope-policy.png)
- [安全边界入口](security-policy.png)
- [手机策略浏览](policy-mobile.png)与[规则跳转到实际步骤](policy-mobile-step.png)

复查命令：

```bash
app/.venv/bin/python scripts/build_policy_catalog.py --check
python3 -m unittest discover -s tests -p test_policy_catalog.py
web/backend/.venv/bin/python -m unittest discover -s web/tests -p test_backend.py
node web/tests/test_policy_evidence.mjs
node web/tests/policy-browser.mjs --live
COMPARISON_AUDIT_OUTPUT=.local/policy-browser/messages \
  node web/tests/comparison-message-audit.mjs --require-current
```
