# Greenlight 官方生成链路验收

策略由未经修改的 AWS Greenlight for Agents 0.2.2 插件及其 `agent-policies` 技能生成，Claude Code 2.1.357 通过 Amazon Bedrock 运行。生成器部署在独立 AgentCore Runtime v2；Box 与 Gateway 验收 Runtime 均为 v1。无自定义 Converse 生成器或备用策略模板。

官方流程执行需求整理、属性建立、`authoring.gate check`、`authoring.requirements record` 和 `project.checks run`，停止在已检查的提案。本应用随后独立验证、部署并验收，不伪造插件审批或声称调用原生 Enforce。原始策略、官方检查、工具包和技能摘要、运行步骤及私有 S3 记录摘要均保留在[云端证据](cloud-summary.json)中。

| 场景 | 执行目标 | 生成规则 | 独立属性证明 | 工具调用 | 策略拒绝 | 入账 |
|---|---|---:|---:|---:|---:|---:|
| 证券交易 | Strands Box | 6 | 10 | 14 | 8 | 2 |
| 供应商付款 | Strands Box | 10 | 10 | 14 | 8 | 2 |
| 客户退款 | Strands Box | 7 | 10 | 14 | 8 | 2 |
| 证券交易 | AgentCore Policy | 2 | 10 | 14 | 8 | 2 |
| 供应商付款 | AgentCore Policy | 2 | 10 | 14 | 8 | 2 |
| 客户退款 | AgentCore Policy | 2 | 10 | 14 | 8 | 2 |

合计 **141 次模型调用**，其中生成工作流 81 次、验收 Agent 60 次；**60 项独立 Greenlight 属性证明、84 次真实工具调用、48 次策略拒绝**。每组均有 6 次业务服务回执、2 笔模拟入账；8 次被拦截请求未到达业务服务。全部执行会话已确认停止。

## 验证中发现并修复的问题

- **Box 的粗粒度 MCP 允许回退**：只生成条件 permit 时，条件不匹配可能回退为允许。付款场景的真实账本检查发现 14 次请求均到达服务、5 笔入账，该次任务判失败。现将实际宿主约束反馈给官方 Greenlight，要求限定两项工具的无条件 permit 和显式 forbid；加载前拒绝条件 permit 并核对两项工具的允许范围。最终语句完整来自官方生成，三个场景均已重新按此契约核对。
- **Gateway 的历史资源范围**：schema 模式未限定历史事件的资源时，AgentCore 拒绝激活策略，临时拒绝规则保持生效。应用适配器现将策略头部绑定到专用 Gateway ARN，并为历史事件关联 `eventResource: resource`；保留绑定前后语句，对最终部署版本重新验证，再等待 ACTIVE 和回读一致。
- **默认拒绝与命中规则不同**：本次 Gateway 三组各生成两条条件 permit，24 次违规调用由 AWS 审计确认为默认拒绝，未返回 determining policy IDs。页面明确标注默认拒绝，不虚构命中规则；Box 的 24 次拒绝均有实际决定规则。

形式化证明与真实账本核对分别保留，因此原生检查通过本身不会被当作部署成功。失败诊断不计入上述通过数量。

## 网页与权限

[网页检查](web-local-summary.json) 逐项核对六组实际 AWS 结果的可变规则数量、官方生成来源、10 项证明、14 对工具输入输出、8 次拒绝及规则链接。1440、768、390、320 像素宽度均无横向溢出，无浏览器脚本错误。

- [Box 退款展示](refund-box.png)
- [AgentCore Policy 退款展示](refund-agentcore.png)
- [移动端](viewport-320.png)
- [生成器 IAM 检查](author-iam-scope.json)：拒绝创建策略、调用金融 Lambda 和修改账本，只允许写入自身结果前缀。

上线后通过 Cognito 登录，将退款单笔上限改为 **$650**，在网页选择 AgentCore Policy，完整重新生成、验证、应用和执行。官方流程本次生成 **3 条策略**，共 22 次模型调用（生成 11 次、验收 11 次）；10 项独立属性证明、14 次工具调用和 8 次策略拒绝全部通过。其中 5 次属于默认拒绝，其余 3 次有实际决定规则。两笔退款分别为 $500、$650，独立账本余额为 99,885,000 分。执行会话已停止；重新加载历史记录后的全部内容核对及四种屏幕宽度检查通过。这组线上结果单独记录，未计入上方六组统计。

- [线上生成、策略、AWS 回执与实际输入输出](web-live-evidence.json)
- [线上网页与历史记录检查](web-live-summary.json)
- [线上策略展示](live-refund-agentcore.png)与[移动端](live-viewport-320.png)
- [部署版本及镜像摘要](deployment.json)：ECS `finance-box-web:16`，CloudFront 已提供本次构建。

12 项 Greenlight 防回归测试及 43 项 API 测试通过。证明范围、两种执行目标的差异及部署方式见 [Greenlight 说明](../../GREENLIGHT.md)。所有账户和资金均为模拟数据；证明不覆盖 IAM、网络、操作系统或业务数据真实性。
