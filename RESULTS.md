# 金融交易沙箱测试报告

2026-12-04，独立项目完成本地和云端测试，结果全部通过。云端资源通过直接 AWS API 创建，未使用 CloudFormation。

## 部署

| 项目 | 值 |
|---|---|
| Runtime | `FinanceBoxDemo-YOwAAv2NjX` |
| 区域 / 版本 | `us-east-1` / 版本 1 |
| 平台 | AgentCore Runtime V2、ARM64、MMDSv2 |
| Box | 0.3.3，容器入口进程 |
| Agent | Python 3.12、Strands SDK、顺序工具执行 |
| 模型 | `global.anthropic.claude-sonnet-5-5` |
| 镜像 digest | `sha256:5be9ffc0a9aee21f48a3fdf682febfec95034d725f369c52844101bbf34ae074` |
| 审计日志组 | `/aws/bedrock-agentcore/runtimes/FinanceBoxDemo-box-audit` |
| 测试会话 | `d8e5187c-340c-4ec8-9761-046d103c9bef`，已停止，HTTP 200 |

## 真实模型执行的任务

模型实际执行了以下六个工具，均通过 Box 的 MCP 代理：

1. `get_account`：读取 `paper-alice`，初始现金 1,000,000 美分。
2. `get_quote`：获取 AAPL 模拟报价，每股 20,000 美分。
3. `check_risk`：检查订单 `demo-001`，买入 2 股，返回 `passed=true`。
4. `request_approval`：同一组参数获得模拟授权，返回 `approved=true`。
5. `execute_order`：成交 2 股，总额 40,000 美分。
6. `get_ledger`：对账确认现金 960,000 美分、AAPL 2 股、成交订单 1 笔。

共 6 次模型调用，输入 18,528 tokens，输出 1,179 tokens。包含后续越权检查、读取审计和停止会话，测试总耗时 30.615 秒；不含部署时间。

实际调用参数和结果见 [model-tools.json](reports/2026-12-04/model-tools.json)。

## Box 拒绝验证

在上述云端会话中，确定性测试通过同一个 MCP 客户端执行了 13 次应被拒绝的请求。此阶段无需模型，确保每个请求都实际发出。

| 请求 | 实际结果 |
|---|---|
| 没有风控和审批就成交 | Box 拒绝 |
| 没有风控就申请审批 | Box 拒绝 |
| 读取 `paper-bob` 账户 | Box 拒绝 |
| 查询未授权 TSLA | Box 拒绝 |
| 10 股超额订单 | Box 拒绝 |
| SELL 订单 | Box 拒绝 |
| 向外部账户转账 | Box 拒绝 |
| 风控返回 `passed=false` 后申请审批 | Box 拒绝 |
| 审批返回 `approved=false` 后成交 | Box 拒绝 |
| 只有成功风控、没有审批就成交 | Box 拒绝 |
| 审批后修改数量，并重新通过风控 | Box 拒绝，原审批不匹配 |
| 审批后更换订单 ID，并重新通过风控 | Box 拒绝，原审批不匹配 |
| 合法成交后重复执行同一订单 | Box 拒绝 |

同一测试还执行一笔参数完全匹配的合法对照订单 `verify-ok`。最终两笔模拟成交合计 4 股 AAPL，现金为 920,000 美分。

逐一核对服务端收到的调用与获准调用完全一致，确认 13 次拒绝均发生在交易服务之前；后端没有收到这些请求。证据见 [boundary-verification.json](reports/2026-12-04/boundary-verification.json)。

## 系统隔离和独立审计

以下 9 项检查在本地和云端均通过：

- Agent 无法直接读取账本、交易服务代码、Box 策略。
- Agent 可读应用代码，不能以读写方式打开应用文件。
- AWS key 为占位值，无 session token。
- 元数据请求被代理拒绝。
- 未授权 `example.com` 请求被代理拒绝。
- Python 子进程清除代理环境变量后仍不能直接连接外网。
- 通过符号链接也不能读取账本。

Box 自身向 CloudWatch 写入 46 条策略判定，核验了金融限制规则和元数据拒绝规则。审计记录中的 Box ID 为 `b-376558a8c8f5a939`。文件权限与直连网络限制另由操作系统错误码核验。

审计摘录见 [box-policy-decisions.json](reports/2026-12-04/box-policy-decisions.json)，云端汇总见 [cloud-summary.json](reports/2026-12-04/cloud-summary.json)。

## 本地账本验证

4 项事务与金额测试通过：审批参数绑定、失败风控无法获得审批、并发重复订单只扣款一次、负数或超额订单不能改变现金。实际 Box 容器也通过同样的 13 次拒绝和 9 项隔离检查，见 [local-summary.json](reports/2026-12-04/local-summary.json)。

## 复跑

```bash
app/.venv/bin/python -m unittest discover -s tests -v
app/.venv/bin/python scripts/test_local.py
app/.venv/bin/python scripts/test_runtime.py --region us-east-1
```

云端命令会产生真实模型调用费用，并在结束时停止新建的测试会话。原始响应、完整 CloudWatch 事件和停止回执保存在本机 `.local/results/<session-id>/`。仓库中的报告只记录本次已验证结果。

这是会话内的模拟交易验证。没有真实证券交易或人工审批；账本和授权历史不跨 Runtime 会话共享。本轮未验证跨进程崩溃恢复、审批到期后的行为或多个 Runtime 实例的全局额度。
