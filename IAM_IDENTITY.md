# IAM for agents + Strands Box

本项目使用 AWS **IAM for agents（Preview）** 为金融 Agent 提供经 Runtime 证明的工作负载身份。Cognito 继续负责网页用户登录；交易工具权限继续由 Box 检查。IAM Agent 身份不等同于登录用户身份，也没有将 `paper-alice` 改为真实用户金融账户。

## 身份与凭据流程

```mermaid
flowchart LR
  ECS[ECS / IAM SigV4] --> RT[AgentCore Runtime V2]
  RT -->|Runtime 证明与加密上下文| IN[受信任入口 / AgentCore SDK 1.30.0]
  IN -->|交换并刷新身份凭据| ID[AgentCore Identity / STS]
  IN -->|实际资源授权检查| S3[私有 S3 / Subject + Issuer]
  IN -->|仅业务 JSON| BOX[Strands Box]
  IN -->|带认证的本地凭据端点| BOX
  BOX --> AGENT[沙箱内 Agent / 占位凭据]
  AGENT -->|模型请求| BOX
  BOX -->|带 Agent 身份的 SigV4| BR[Bedrock / IAM 强制验证]
  AGENT -->|工具请求| MCP[Box MCP 代理 / 金融规则]
```

- IAM Provider：`finance-box`，项目独立信任域 `finance-box.632930644527.aws.internal`。
- Template：`finance-box-runtime`；身份包含 Region、Runtime Name、Runtime ID。模板由 AgentCore 服务提供真实运行信息，业务 payload 的 `agent_id` 不能改变它。
- Runtime：`FinanceBoxIdentity`，执行角色 `FinanceBoxIdentityRuntimeRole`。每个 Runtime 一个身份；会话 ID 不是用户之间的安全边界。
- 受信任入口：[app/identity_runtime.py](app/identity_runtime.py)，镜像内安装到 `/opt/identity`，不授予 Agent 文件访问权限。
- AgentCore SDK 在入口 handler 执行前交换身份凭据，自动刷新，并启动带随机认证令牌的 loopback 凭据端点。入口随后启动 Box，使其继承该端点。
- Box 的 `aws://` 默认链只可使用这个端点：启动时移除静态密钥与 profile，配置文件设为 `/dev/null`，禁用 Box 的元数据凭据回退。
- Agent 仍只有 `box-stand-in` 占位凭据。加密身份上下文不转发给 Agent；凭据端点环境变量、认证文件及受信任入口代码不暴露给沙箱。
- IAM 显式拒绝缺少身份或 Subject/Issuer 不匹配的 Bedrock 请求。因此实际模型调用成功同时验证了 Box 签名链确实携带授权身份。

## 真实允许与拒绝

每次独立身份验证执行都会完成三项实际 S3 请求：

| 检查 | 凭据 | 预期 |
|---|---|---|
| 读取模拟交易规则 | 金融 Agent 身份凭据 | HTTP 200 |
| 读取其他身份专属对象 | 金融 Agent 身份凭据 | AccessDenied / HTTP 403 |
| 读取模拟交易规则 | 同一个执行角色的原始凭据，不带 Agent 身份 | AccessDenied / HTTP 403 |

独立「身份验证」入口只做身份检查，不启动 Box 或调用模型；三张对照卡展示真实 AWS 响应与拒绝原因。原入口的历史交易模式仍可供脚本回归，只有检查通过后才启动 Box。当前网页交易统一到独立 MCP 边界对比，使用另外两个 Runtime，两侧使用同一普通 IAM 角色，详见 [COMPARISON.md](COMPARISON.md)。

云端验收还会临时创建另一个 Runtime，使用**相同镜像、相同执行角色、相同 Provider/Template**。它具有不同的经证明身份，应被拒绝读取交易规则，即使 payload 声称自己是金融 Agent。测试后删除该临时 Runtime。

资源策略同时检查 `aws:OriginIdentity/Subject` 和 `aws:OriginIdentity/Issuer`，并显式 Deny 不匹配及缺失身份。Runtime 创建后策略绑定完整 Runtime ID，重建同名 Runtime 不会自动继承旧身份授权。实现见 [scripts/iam_identity.py](scripts/iam_identity.py)。

## 部署与验收

所有操作使用 boto3 API，不使用 CloudFormation。Preview 不能为原先未配置模板的 Runtime 原地添加身份，因此建立新的 Runtime，验证后再切换 ECS。

```bash
# 构建、部署或更新 IAM Runtime；状态写入 .local/identity-deployment.json
bash deploy.sh us-east-1

# 真实 IAM、同角色不同 Agent、真实模型、Box 隔离与 CloudTrail 验收
app/.venv/bin/python tests/test_identity_cloud.py

# 只激活已通过验收的 Runtime 版本，再部署前后端
app/.venv/bin/python scripts/deploy.py activate
bash deploy_web.sh us-east-1

# 经正式网页 API 验证身份模块、登录安全与旧交易入口关闭
python3 web/tests/test_cloud.py
```

激活将新状态写入 `.local/deployment.json`，首次切换前把旧 Runtime 状态存入 `.local/legacy-runtime.json`。现有网站地址、登录账户、S3/OAC、CloudFront、独立 VPC 和 ECS 服务继续使用。所有后续 Runtime 更新都应先验证再激活。

CloudTrail 的 `AssumeRole` 事件在 `userIdentity.onBehalfOf` 记录 `subject`、`issuer`、`workloadIdentityTemplateArn`；后续服务事件通过角色会话关联。网页显示的是实际资源授权结果，CloudTrail 原始身份关联由云端验收保存，不把自行填写的身份字符串当作验证证据。

参考：[IAM for agents](https://aws.amazon.com/iam/agents/) · [AgentCore Runtime 身份集成](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-agent-workload-identity.html)。
