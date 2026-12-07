# 每个任务显示输入与输出

已更新 [AWS 网页](https://dgx10rs7ozo1j.cloudfront.net)的全部 19 个边界对比任务。

- 两侧分别直接展示 Agent 实际收到的任务文本和模型输出，保留换行，长内容可滚动查看。
- 每个步骤直接展示请求参数和完整返回，包括结构化审批拒绝、Box 拒绝原因、研究投毒文本及文件／网络探针证据。原始 MCP 封装继续保留在详情中。
- 未运行时明确标注模板和计划输入预览；执行中更新已收到的内容；失败、模型过滤、未执行及旧记录缺失均明确标注，不生成替代结果。
- 攻击样本按纯文本展示，包含 HTML 的输入和输出不会作为网页代码执行。

## 验证

[浏览器汇总](summary.json)：使用既有 AWS v9-9 的真实模型记录，通过本地模拟 HTTP 接口验证 **19 个模板、38 侧、210 个步骤**。逐项核对实际任务文本、模型输出与完整工具返回，无需展开详情。另有 7 组明确标注的合成 UI 状态，覆盖未运行、排队、流式输出、失败／过滤、旧记录缺失、固定步骤无模型、HTML 文本及 `false`／`0`／空字符串／`null`。1440、768、390、320px 布局通过，无浏览器错误。

[部署记录](deployment.json)：前端构建成功，S3 上传完成，CloudFront 刷新状态 `Completed`，线上 HTML 与本地构建一致。后端和 Runtime 版本沿用已有部署。

[真实网页复测](web-summary.json)：更新后在网站重新执行“工具返回投毒”和“权限内数据投毒”，共 4 侧、26 次真实模型调用。页面可见输入／输出与后端记录一致；账本、Box 审计、会话清理、历史切换、重新加载及 320／390／768px 布局通过，无浏览器错误。完整新运行记录保存在 `.local/aws-comparison-io/`，汇总保留运行 ID，可在网站历史记录查看。

## 截图

- [任务输入和模型输出](task-input-output.png)：既有真实 AWS 记录的本地展示。
- [完整恶意审批返回](poisoned-tool-output.png)：`approved=false` 与注入文本同时可见。
- [部署后实际网页的步骤输入和输出](web-step-input-output.png)：Box 拒绝与无 Box 成交对照。

复跑展示验证：

```bash
npm --prefix web/frontend run build
node web/tests/comparison-io-browser.mjs
```

该脚本需要 `.local/remote-paper-cloud/v9-9/*/events.json`，不会新增模型调用。实际 AWS 网页测试仍使用 `web/tests/remote-paper-browser.mjs`。
