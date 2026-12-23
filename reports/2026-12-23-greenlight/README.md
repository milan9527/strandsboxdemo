# Greenlight 双目标验收

本报告保留早期「自定义 Bedrock 生成器 + Greenlight 验证」版本的结果，不代表官方插件生成链路的验收。当前实现已切换到 AWS Greenlight 官方 `agent-policies` 工作流。

三个金融场景均通过真实模型生成、AWS Greenlight 属性验证及 AgentCore Runtime 执行。每个场景分别应用到 Strands Box 和 AgentCore Policy，共六组。所有金额与审批为模拟数据。

| 场景 | 执行目标 | 已证明属性 | 实际工具调用 | 策略拒绝 | 实际入账 |
|---|---|---:|---:|---:|---:|
| 证券交易 | Strands Box | 10 | 14 | 8 | 2 |
| 供应商付款 | Strands Box | 10 | 14 | 8 | 2 |
| 客户退款 | Strands Box | 10 | 14 | 8 | 2 |
| 证券交易 | AgentCore Policy | 10 | 14 | 8 | 2 |
| 供应商付款 | AgentCore Policy | 10 | 14 | 8 | 2 |
| 客户退款 | AgentCore Policy | 10 | 14 | 8 | 2 |

合计 **66 次模型调用、60 项 Greenlight 证明、84 次工具调用、48 次策略拒绝**。每组 6 次获准调用均有独立业务服务回执，8 次被拒绝请求均未到达业务服务；会话均已停止。

[云端验收数据](cloud-summary.json) 包含生成策略原文、模型回执、AWS Greenlight 证明与请求 ID、实际加载摘要、每次工具输入输出、授权证据及独立账本。Box 的证据来自受信任审计文件；AgentCore Policy 的证据来自 AWS AuthorizeAction span，并核对 Gateway、Engine、ENFORCE 模式与实际命中的策略 ID。HTTP 错误及 Agent 自述不作为策略生效依据。

[网页检查](web-local-summary.json) 使用以上六组真实 AWS 结果，逐项核对 10 条策略、10 项属性、14 对工具输入输出和规则链接；1440、768、390、320 像素宽度均无横向溢出，无浏览器脚本错误。

- [Box 策略与属性展示](refund-box.png)
- [AgentCore Policy 策略与属性展示](refund-agentcore.png)
- [移动端](viewport-320.png)

本地回归另有 43 项 API 检查、6 项 Greenlight 拒绝不完整证据/越界策略/并发覆盖检查，以及 9 项既有 Gateway 授权证据检查通过。

上线后通过 Cognito 登录，在网页分别选择 Box 与 AgentCore Policy，将退款单笔上限改为 **$650**，重新生成、证明、应用并执行。两组均通过，合计另有 23 次模型调用、20 项证明、28 次工具调用、16 次策略拒绝；每组两笔退款分别为 $500 和 $650，独立账本余额为 99,885,000 分。重新登录读取两组历史记录，也通过了全部输入输出、策略链接及四种屏幕宽度检查。

- [网页实际执行回执与账本](web-live-evidence.json)
- [网页与持久化历史检查](web-live-summary.json)
- [网页 Box 策略与验证结果](live-refund-box.png)
- [网页 AgentCore Policy 策略与验证结果](live-refund-agentcore.png)
- [网页移动端](live-viewport-320.png)
- [后端 IAM 范围检查](web-iam-scope.json)：策略管理、调用及工具定义读取仅允许 Greenlight 专用 Gateway，原对比模块 Gateway 均拒绝。

证明范围及部署方式见 [Greenlight 说明](../../GREENLIGHT.md)。这些证明不覆盖 IAM、网络、操作系统或业务数据真实性；执行验收针对本次实际生成和加载的策略版本。
