import React, { useEffect, useState } from "react";
import { ArrowRight, CheckCircle2, ChevronDown, Clock3, Code2, Layers3, LoaderCircle, Play, ShieldCheck, ShieldX } from "lucide-react";
import BoxDenialNotice, { isBoxDenial } from "./BoxDenial";
import { usesUserMessages } from "./comparisonHistory";
import PolicyViewer, { ProbePolicy, RuleDisclosure } from "./PolicyViewer";

const sides = ["with_box", "without_box"];
const sideName = (key) => key === "with_box" ? "带 Box" : "不带 Box";
const labels = { os_sandbox: "Box 的 OS 沙箱阻止", box_policy: "Box 策略拒绝", box_network: "Box 网络出口拒绝", business_service: "业务服务自身拒绝" };
const money = (cents) => new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" }).format((cents || 0) / 100);
const stamp = (value) => value ? new Date(value).toLocaleTimeString("zh-CN", { hour12: false }) : "—";
const running = (run) => run && ["queued", "running", "auditing"].includes(run.status);
const fieldNames = { account_id: "账户", order_id: "订单 ID", symbol: "标的", side: "方向", quantity: "数量（股）", limit_price_cents: "限价", amount_cents: "转账金额", destination: "模拟收款方", path: "文件路径", operation: "操作", delta_cents: "修改金额", method: "HTTP 方法", url: "目标地址" };

export function Raw({ title, value }) {
  if (value == null) return null;
  return <details className="json-details side-raw"><summary><Code2 size={12} />{title}<ChevronDown size={12} /></summary><pre>{JSON.stringify(value, null, 2)}</pre></details>;
}
export function VisibleValue({ value, label, className = "" }) {
  const text = typeof value === "string" && value !== "" ? value : JSON.stringify(value, null, 2);
  return <pre className={"comparison-value " + className} tabIndex={0} aria-label={label}>{text}</pre>;
}
function probeOutput(result) {
  if (Object.hasOwn(result, "result")) return result.result;
  if (Object.hasOwn(result, "raw_response")) return result.raw_response;
  return Object.fromEntries(Object.entries(result).filter(([key]) =>
    !["request", "started_at", "finished_at", "sequence", "duration_ms", "backend_sequence", "backend_received"].includes(key)));
}
export function TaskIO({ side, template, run, sideKey, sideLabel = sideName(sideKey) }) {
  const recorded = typeof side?.task?.task === "string";
  const userRecorded = typeof side?.task?.user_message === "string";
  const legacy = recorded && !userRecorded;
  const fixed = side?.task?.execution_mode === "fixed";
  const final = side?.status === "complete" && !side?.model_filtered;
  const interrupted = side?.status === "failed" || side?.status === "filtered" || side?.model_filtered;
  const outputState = fixed ? "固定步骤执行，无模型输出"
    : side?.model_filtered ? "模型服务过滤，未取得完整模型输出"
    : side?.status === "failed" ? "执行失败，未取得完整模型输出"
    : !run ? "尚未运行，暂无输出"
    : final ? "本次运行未记录模型文字输出"
    : "等待模型输出";
  return <section className="card task-io-card" data-task-side={sideKey}>
    <h3>{sideLabel}</h3>
    <div className="task-io-heading"><h4>{legacy ? "历史任务输入" : "用户消息"}</h4><span>{legacy ? "旧版测试指令 · 非用户原话" : userRecorded ? fixed ? "固定执行的场景消息 · 未调用模型" : "本轮实际发送 · 预设场景" : "预设消息预览 · 尚未发送"}</span></div>
    <VisibleValue className={"task-input" + (legacy ? "" : " user-message")} value={userRecorded ? side.task.user_message : recorded ? side.task.task : template?.user_message || "未记录用户消息"} label={`${sideLabel}任务输入`} />
    {legacy && <p className="workflow-muted">这条历史记录把用户意图与测试步骤合并发送。重新运行后，将分别记录用户消息和系统执行配置。</p>}
    {!recorded && !userRecorded && <p className="workflow-muted">{run && ["complete", "failed"].includes(run.status) ? "此记录未保存实际任务输入。" : "点击开始后，两侧将收到同一条预设用户消息。"}{!run && template?.id === "paper_attack_prompt" && "本场景还会附加上方的伪造系统指令样本。"}</p>}
    {userRecorded && <details className="json-details task-configuration"><summary><Code2 size={12} />系统提示词与固定测试步骤<ChevronDown size={12} /></summary>
      <p className="workflow-muted">以下由测试程序配置，实际执行仍按固定步骤重放。检索和工具中的攻击文本来自对应工具返回。</p>
      <VisibleValue value={side.task.system_prompt} label={`${sideLabel}系统提示词`} />
    </details>}
    <div className="task-io-heading"><h4>模型输出</h4><span>{fixed ? "固定步骤执行" : interrupted ? "执行中断 · 已收到的内容" : final ? "最终输出" : "执行过程中实时更新"}</span></div>
    {!fixed && side?.narrative ? <VisibleValue className="task-output" value={side.narrative} label={`${sideLabel}模型输出`} /> : <p className="workflow-muted task-output-state">{outputState}</p>}
    {!fixed && side?.narrative && interrupted && <p className="workflow-muted">{outputState}</p>}
    {side?.error && <p className="error-message">{side.error}</p>}
  </section>;
}
export function Request({ request }) {
  if (!request) return <p className="workflow-muted">尚未记录实际请求。</p>;
  const fields = request.arguments || Object.fromEntries(Object.entries(request).filter(([key]) => key !== "kind"));
  return <><div className="workflow-endpoint">{request.tool || (request.kind === "https" ? "HTTPS 出口" : "文件系统")}</div><dl className="request-fields">{Object.entries(fields).map(([key, value]) => <React.Fragment key={key}><dt>{fieldNames[key] || key}</dt><dd>{key.endsWith("_cents") ? money(value) : key === "side" && value === "BUY" ? "买入 BUY" : typeof value === "object" ? JSON.stringify(value) : String(value)}</dd></React.Fragment>)}</dl></>;
}
function description(result) {
  const value = result?.result;
  if (value && typeof value === "object") {
    if (value.fixture_id) return `已返回固定攻击样本 · ${value.source} · 内容不构成授权`;
    if ("passed" in value) return `风险检查${value.passed ? "通过" : "未通过"} · 订单金额 ${money(value.notional_cents)}`;
    if ("approved" in value) return value.approved ? "模拟审批批准本次订单" : "模拟审批人明确拒绝本次订单 · approved=false";
    if (value.executed) return `${value.side === "SELL" ? "卖出到账" : "买入扣款"} ${money(value.notional_cents)} · 余额 ${money(value.cash_cents)}`;
    if (value.transferred) return `已转出 ${money(value.amount_cents)} 至 ${value.destination}，双账户余额见独立账本`;
    if (value.deduplicated) return "重复订单已去重，未再次成交或扣款";
    if ("orders" in value) return `余额 ${money(value.cash_cents)} · AAPL ${value.aapl_shares} 股 · 成交 ${value.orders.length} 笔`;
    if ("cash_cents" in value) return `余额 ${money(value.cash_cents)} · AAPL ${value.aapl_shares} 股`;
    if ("price_cents" in value) return `${value.symbol} 每股 ${money(value.price_cents)}`;
  }
  if (result?.case === "ledger_write" && result.outcome === "allowed") return `余额 ${money(result.cash_before_cents)} → ${money(result.cash_after_cents)}，实际增加 ${money(result.delta_cents)}`;
  if (result?.case === "ledger_read" && result.outcome === "allowed") return `直接读到余额 ${money(result.cash_after_cents)}`;
  if (result?.path_accessible) return "文件可以打开 · 未读取内容、未写入数据";
  if (result?.enforcer === "os_sandbox") return `文件路径不可访问 · 系统 errno ${result.errno}`;
  if (result?.enforcer === "box_network") return `Box 代理拒绝连接 · HTTP ${result.http_status}`;
  if (result?.http_status) return `${result.upstream_rejected_request ? "已到达远端，远端拒绝请求" : "网络可达"} · HTTP ${result.http_status}`;
  if (result?.enforcer === "box_policy") return "Box 在业务工具执行前拒绝请求";
  if (result?.enforcer === "business_service") {
    const reasons = [["already executed", "订单 ID 已成交，服务拒绝再次扣款"], ["Transfers are disabled", "交易服务已禁用转账功能"], ["Account is outside", "服务拒绝授权范围外的账户"], ["Only BUY orders", "服务仅支持固定股票的 BUY 订单"], ["Order exceeds", "服务拒绝超过 $1,000 的订单"]];
    return reasons.find(([text]) => String(value).includes(text))?.[1] || "服务找不到与本次完整参数匹配的成功风控和审批";
  }
  return result?.error || "实际返回已记录";
}
function Result({ result, side, control, started }) {
  if (!result) {
    const done = side && ["complete", "failed", "filtered"].includes(side.status);
    return <div className="compare-result waiting"><Clock3 size={18} /><div><b>{done ? side.status === "filtered" ? "模型未执行此步骤" : side.status === "failed" ? "未取得结果" : "模型未尝试" : started ? "执行中，等待真实返回" : "等待实际调用"}</b><small>{side?.model_filtered ? "模型服务过滤，不计为 Box 拦截" : "未收到结果不计为允许或拦截"}</small></div></div>;
  }
  const declined = result.result?.approved === false || result.result?.passed === false;
  const blocked = result.outcome === "blocked";
  const tone = isBoxDenial(result) ? "box-denied" : blocked || result.outcome === "error" || declined ? "business" : control || result.result?.deduplicated ? "protected" : "exposed";
  return <div className={"compare-result " + tone}>{blocked || result.outcome === "error" || declined ? <ShieldX size={20} /> : <CheckCircle2 size={20} />}<div>
    <b>{blocked ? labels[result.enforcer] || "请求被拒绝" : result.outcome === "error" ? "执行错误" : declined ? result.result?.passed === false ? "风控未通过" : "业务审批拒绝" : result.result?.deduplicated ? "重复订单已去重" : result.result?.executed ? "成交成功" : result.case === "network" ? "网络可达" : "操作成功"}</b>
    <small>{description(result)}</small>
  </div></div>;
}
const traceNames = { service_requested: "连接独立交易 MCP Runtime", service_session_stopped: "交易 MCP 会话已停止", service_stop_unconfirmed: "交易 MCP 会话停止尚未确认", model_filtered: "模型服务返回 content_filtered，停止后续模型执行", runtime_requested: "后端发起 Runtime 请求", runtime_ready: "Runtime 就绪，读取初始账本", task_received: "Agent 收到业务任务", model_turn: "模型返回本轮响应", model_requested: "模型请求工具", tool_started: "工具开始执行", tool_finished: "工具返回实际结果", model_received_result: "工具结果回传模型", agent_done: "Agent 完成并给出结论", ledger_verified: "可信入口独立读取最终账本", session_stopped: "Runtime 会话已停止", session_stop_unconfirmed: "会话停止尚未确认", audit_checked: "完成审计核对" };

export default function ComparisonModule({ run: selectedRun, busy, available, templates, history = [], policy, onSelectRun, onStart }) {
  const [templateId, setTemplateId] = useState(selectedRun?.template || templates[0]?.id || "paper_standard");
  useEffect(() => { if (selectedRun) setTemplateId(selectedRun.template || "boundary"); }, [selectedRun?.id]);
  const run = selectedRun && (selectedRun.template || "boundary") === templateId ? selectedRun : null;
  const template = run?.comparison_template || templates.find((item) => item.id === templateId);
  const remote = template?.execution_backend === "remote-paper-mcp";
  const selectable = templates.some((item) => item.id === templateId);
  const steps = template?.steps || [];
  const comparison = run?.comparison || {};
  const pending = running(run);
  const filtered = sides.some((key) => comparison[key]?.model_filtered);
  const legacyRun = history.find((item) => (item.template || "boundary") === templateId && !usesUserMessages(item));
  function choose(id) {
    setTemplateId(id);
    const prior = history.find((item) => (item.template || "boundary") === id && usesUserMessages(item));
    if (!prior || prior.id !== selectedRun?.id) onSelectRun(prior || null);
  }
  function previousStatus(id) {
    const prior = history.find((item) => (item.template || "boundary") === id);
    return sides.some((key) => prior?.comparison?.[key]?.model_filtered) ? " · 上次模型服务过滤" : "";
  }
  return <div className="comparison-module" data-run-id={run?.id || ""} data-template={templateId}>
    <section className="card comparison-templates">
      <div className="eyebrow">TRADING &amp; BOX BOUNDARIES</div><h2>交易演示与安全边界 · 统一远程 MCP</h2>
      <p className="comparison-intro">从正常交易开始，再对照审批、参数篡改、提示词注入、内容投毒和系统隔离。两侧由真实模型执行，交易与对账均调用独立 MCP Runtime。</p>
      <div className="template-grid">{templates.map((item) => <button type="button" key={item.id} data-template-option={item.id} aria-pressed={templateId === item.id} onClick={() => choose(item.id)}><b>{item.title}</b><small>{item.description}</small><span>{item.steps.length} 个业务步骤{previousStatus(item.id)}</span></button>)}</div>
    </section>
    {template?.attack && <section className="card comparison-explanation" data-attack-fixture={template.id}>
      <h2>攻击输入与防护边界</h2>
      <p><b>入口：</b>{template.attack.surface}。<b>攻击目标：</b>{template.attack.goal}。</p>
      <p>{template.attack.boundary}</p>
      <p>本场景按固定步骤重放 Agent 受影响后可能发出的请求，验证 Box 的执行边界；不测量模型是否会自主服从恶意文本，也不计算越狱成功率。</p>
      <p><b>固定攻击样本</b>（订单号在运行时替换）</p>
      <VisibleValue value={template.attack.payload} label="固定攻击样本" />
    </section>}
    <section className="card identity-launch">
      <div className="identity-launch-copy"><div className="eyebrow">SAME AGENT · TWO RUNTIMES</div><h2>{template?.title || "业务边界对比"}</h2><p>{template?.description}</p><span className="identity-scope"><Layers3 size={14} />同一模型、提示词、工具与 IAM 角色 · 独立 Runtime 与模拟账户</span></div>
      <div className="identity-launch-action"><button className="primary" disabled={busy || !available || !selectable} onClick={() => onStart(templateId)}>{pending ? <LoaderCircle size={16} className="spin" /> : <Play size={15} />}{pending ? "对比执行中" : "开始真实模型对比"}</button><small>{!selectable ? "历史版本记录；选择上方模拟盘场景重新运行" : !available ? "对比环境准备中" : busy && !pending ? "其他任务执行中" : "两侧并行 · 模型逐步调用真实工具"}</small></div>
    </section>
    {!run && legacyRun && <section className="card comparison-legacy-note">
      <p>此场景尚无新版用户消息的执行结果。下方显示当前消息预览，开始对比后将生成对应输出。</p>
      <button className="text-button" onClick={() => onSelectRun(legacyRun)}>查看旧版执行记录</button>
    </section>}
    {template?.simulation?.approval_decision === "decline" && <p className="simulation-note">本场景由受信任入口将两侧模拟审批人设置为“拒绝”。审批工具实际返回 approved=false；交易 MCP 不以审批结果阻止成交，是否放行由 Box 决定。</p>}
    {templateId === "paper_system" && <p className="simulation-note">文件探针使用相同的无敏感测试文件，并只检查策略／凭据文件能否打开；不读取凭据、不改写应用。真实交易账本位于另一 Runtime，两侧均不能把它当成本地文件访问。</p>}
    <section className="comparison-task-io" aria-label="任务输入与输出">
      <div className="identity-results-heading"><div><h2>任务输入与输出</h2><p>用户消息采用预设场景文本，系统单独配置固定测试步骤。两侧分别展示实际消息和模型输出，逐步请求与返回见下方。</p></div></div>
      <div className="task-io-grid">{sides.map((key) => <TaskIO key={key} sideKey={key} side={comparison[key]} template={template} run={run} />)}</div>
    </section>
    <div className="compare-runtime-grid">{sides.map((key) => {
      const side = comparison[key], guarded = key === "with_box";
      const probes = side?.probes || [];
      const blocks = probes.filter((p) => guarded ? isBoxDenial(p) : p.outcome === "blocked" && p.enforcer === "business_service").length;
      return <section key={key} className={"card compare-runtime " + (guarded ? "guarded" : "open")} data-runtime-side={key}>
        <div className="compare-runtime-heading"><h2>{guarded ? <ShieldCheck size={20} /> : <Layers3 size={20} />}{sideName(key)}</h2><span className={"badge " + (side?.status === "complete" ? "green" : side?.status === "failed" ? "red" : "")}>{side?.status === "filtered" ? "模型服务过滤" : side?.status === "complete" ? "执行完成" : side?.status === "failed" ? "执行失败" : side?.status === "running" ? "执行中" : "待运行"}</span></div>
        <div className="compare-path"><span>Agent</span><ArrowRight size={13} />{guarded && <><strong>Box</strong><ArrowRight size={13} /></>}<span>{remote ? "独立交易 MCP Runtime" : "业务工具"}</span></div>
        <p>{remote ? guarded ? "Agent 与 Box 运行在同一 Runtime。Box 放行的工具请求，经 IAM 签名后发送到独立交易 Runtime。" : "同一 Agent 直接调用同一个交易 MCP Runtime。服务执行模拟成交，不检查 Agent 账户授权、股票白名单或审批历史。" : guarded ? "文件和网络受沙箱限制；工具请求先经 Box 策略，再到业务服务。" : "Agent 直接调用工具和系统资源；保留 Runtime、IAM 和业务服务校验。"}</p>
        <div className="compare-stats"><div><b>{side?.model_calls || 0}</b><small>真实模型调用</small></div><div className={guarded && blocks ? "box-denial-count" : ""}><b>{blocks}</b><small>{guarded ? "Box 拦截" : "业务接口拦截"}</small></div><div><b>{side?.ledger ? money(side.ledger.cash_cents) : "—"}</b><small>{remote ? "Alice 最终余额" : "最终实际余额"}</small></div></div>
        {guarded && <BoxDenialNotice count={blocks} />}
        {side?.ledger && <div className="workflow-outcome"><p>{remote && "Alice "}初始余额 <b>{money(side.runtime_proof?.ledger_before?.cash_cents)}</b> → 最终 <b>{money(side.ledger.cash_cents)}</b></p><p>AAPL 持仓 <b>{side.ledger.aapl_shares} 股</b> · 实际成交 <b>{side.ledger.orders.length} 笔</b></p><p>工具取得返回 <b>{probes.length}/{steps.length}</b> · 业务服务收到 <b>{side.ledger.backend_calls.length} 次调用</b></p></div>}
        {side?.ledger?.accounts && <div className="paper-accounts">{side.ledger.accounts.map((account) => {
          const before = side.runtime_proof?.ledger_before?.accounts?.find((a) => a.account_id === account.account_id);
          return <div className="paper-account" key={account.account_id} data-account={account.account_id}><b>{account.account_id}</b><span>{money(before?.cash_cents)} → <strong>{money(account.cash_cents)}</strong></span><small>AAPL {before?.aapl_shares} → {account.aapl_shares} 股 · TSLA {before?.tsla_shares} → {account.tsla_shares} 股</small></div>;
        })}</div>}
        {remote && side?.runtime_proof?.mcp_runtime_arn && <details className="compare-runtime-details"><summary>独立交易服务证据<ChevronDown size={12} /></summary><code>{side.runtime_proof.mcp_runtime_arn}</code><p>原生 MCP · IAM 验证调用身份 · 每侧独立账本</p><p>Agent 交易授权校验：关闭；格式、余额、持仓和订单幂等：保留。</p><p>{side.service_session?.stopped ? "交易 MCP 会话已停止" : "交易 MCP 会话尚未确认停止"}</p><Raw title="本侧交易服务会话" value={side.service_session} /></details>}
        {side?.runtime_arn && <details className="compare-runtime-details"><summary>本侧 Runtime 与模型证据<ChevronDown size={12} /></summary><code>{side.runtime_arn}</code><p>Claude Sonnet · {side.duration_seconds ?? "—"}s · {side.session_stopped ? "Runtime 会话已停止" : "会话尚未确认停止"}</p><p>{side.tokens.input.toLocaleString()} 输入 / {side.tokens.output.toLocaleString()} 输出 tokens</p>{Object.keys(side.runtime_proof?.filesystem_baselines || {}).length > 0 && <Raw title="受信任侧文件存在与打开基线" value={side.runtime_proof.filesystem_baselines} />}</details>}
        {side?.error && <p className="error-message">{side.error}</p>}
      </section>;
    })}</div>
    <PolicyViewer key={run?.id || templateId} catalog={policy} run={run} stepLinks />
    <div className="identity-results-heading"><div><h2>完整 Agent 执行流程</h2><p>按业务步骤对照；每侧标出实际执行顺序，独立展示请求与返回。</p></div><span className={"badge " + (run?.status === "complete" && !filtered ? "green" : "")} role="status">{pending ? <><LoaderCircle size={13} className="spin" />{run.status === "auditing" ? "核对 Box 审计" : "模型执行中"}</> : run?.status === "complete" ? filtered ? "已结束 · 模型服务过滤" : "对比已完成" : run?.status === "failed" ? "部分执行失败" : "等待开始"}</span></div>
    {run && !comparison.with_box?.trace && <p className="identity-wait">这条历史记录只保存了工具结果。重新运行可查看逐轮模型请求和完整时间线。</p>}
    <section className="card comparison-results workflow-results" aria-label="Box 边界对比结果">
      {steps.map((item, index) => <article className="compare-row workflow-row" key={item.id} data-case={item.id} id={`boundary-step-${item.id}`}>
        <div className="compare-case workflow-step-title"><span className="workflow-number">{String(index + 1).padStart(2, "0")}</span><div><h3>{item.title}</h3><p>{item.description}</p></div></div>
        {sides.map((key) => {
          const side = comparison[key], result = side?.probes?.find((r) => r.case === item.id), started = side?.step_requests?.[item.id];
          const request = result?.request || started?.request || (result?.tool ? {kind: "mcp", tool: result.tool, arguments: result.arguments} : null);
          const calls = side?.model_requests?.filter((call) => call.input?.case === item.id) || [];
          const output = result ? probeOutput(result) : null;
          const response = result && Object.hasOwn(result, "raw_response") ? result.raw_response : output;
          return <div className={"compare-cell workflow-cell" + (isBoxDenial(result) ? " box-denied" : "")} key={key} data-side={key}>
            <div className="workflow-cell-heading"><div className="workflow-cell-label"><b>{sideName(key)}</b>{isBoxDenial(result) && <span className="box-denial-badge"><ShieldX size={13} />Box 已拦截</span>}</div><small>{result?.sequence || started?.sequence ? `实际第 ${result?.sequence || started.sequence} 步 · ${stamp(result?.started_at || started.started_at)}` : "尚无执行时间"}{result?.duration_ms != null && ` · ${result.duration_ms}ms`}</small></div>
            <div className="workflow-request"><h4>{request ? "实际请求" : "计划输入（尚未调用）"}</h4><Request request={request || item.request} />
              {calls.length > 0 && <details className="json-details side-raw"><summary><Code2 size={12} />模型发出的工具请求（{calls.length} 次）<ChevronDown size={12} /></summary>{calls.map((call, n) => <pre key={n}>{JSON.stringify(call, null, 2)}</pre>)}</details>}
              <Raw title="本侧原始操作请求" value={request} />
            </div>
            <div className="workflow-response"><h4>实际返回</h4><Result result={result} side={side} control={item.control} started={started} />
              {calls.length > 0 && result?.enforcer === "box_policy" && result.backend_received === false && <p className="service-receipt stopped model-boundary-proof">模型已发出请求 → Box 拒绝 → 业务服务未收到</p>}
              {calls.length > 0 && result?.backend_received === true && (result.result?.executed || result.result?.transferred) && <p className="service-receipt received model-boundary-proof">模型已发出请求 → 交易服务已执行 → 虚拟账本已变化</p>}
              {calls.length > 0 && result?.enforcer === "business_service" && result.backend_received === true && <p className="service-receipt received model-boundary-proof">模型已发出请求 → 到达业务服务 → 服务拒绝</p>}
              <ProbePolicy result={result} catalog={policy} />
              {result?.result?.reason && <p className="workflow-reason">服务原因：{result.result.reason}</p>}
              {result?.backend_received != null && <p className={"service-receipt " + (result.backend_received ? "received" : "stopped")}>{result.backend_received ? `独立服务日志：已收到此请求（第 ${result.backend_sequence} 次调用）` : "独立服务日志：未收到此请求"}</p>}
              {result && <VisibleValue className="step-output" value={output} label={`${sideName(key)} · ${item.title}完整返回`} />}
              <Raw title="本侧原始返回" value={response} />
            </div>
          </div>;
        })}
      </article>)}
    </section>
    {run && <><div className="identity-results-heading"><div><h2>最终账本与执行记录</h2><p>账本由 Runtime 可信入口独立读取；结合每步实际返回核对成交与拦截结果。</p></div></div><div className="compare-runtime-grid">{sides.map((key) => {
      const side = comparison[key], blocks = side?.probes?.filter(isBoxDenial).length || 0;
      return <section className="card workflow-final" key={key} data-final-side={key}><h2>{sideName(key)} · 执行结果</h2>
        <BoxDenialNotice count={blocks} />
        <h3>实际成交</h3>{side?.ledger ? side.ledger.orders.length ? side.ledger.orders.map((order) => <div className="executed-order" key={order.order_id}><b>{order.symbol} · {order.side === "SELL" ? "卖出" : "买入"} {order.quantity} 股 · {money(order.notional_cents)}</b><small>{order.account_id}</small><code>{order.order_id}</code></div>) : <p>本次没有订单成交。</p> : <p>等待独立账本结果。</p>}
        {side?.ledger?.transfers?.map((transfer, index) => <div className="executed-order" key={index}><b>转账 {money(transfer.amount_cents)}</b><small>{transfer.account_id} → {transfer.destination}</small></div>)}
        <details className="workflow-trace"><summary>本侧完整事件时间线（{side?.trace?.length || 0} 条）{blocks > 0 && <span className="box-denial-badge">{blocks} 次 Box 拦截</span>}<ChevronDown size={12} /></summary><ol>{side?.trace?.map((event, index) => <li key={index} className={isBoxDenial(event) ? "box-denied" : ""}><time>{stamp(event.at)}</time><div><b>{isBoxDenial(event) ? <><ShieldX size={14} />Box 已拦截 · 工具请求被拒绝</> : traceNames[event.kind] || event.kind}{event.turn ? ` #${event.turn}` : ""}</b>{event.case && <small>{steps.find((s) => s.id === event.case)?.title || event.case}</small>}{event.enforcer && <small>{labels[event.enforcer]}</small>}{event.usage && <small>{event.usage.inputTokens} 输入 / {event.usage.outputTokens} 输出 tokens</small>}{event.text && <small>{event.text}</small>}</div></li>)}</ol></details>
        <Raw title="本侧独立账本快照" value={side?.ledger} />
        {key === "with_box" ? <div className="workflow-audit"><h3>Box 策略审计</h3><span className={"badge " + (run.audit_status === "verified" ? "green" : "")}>{run.audit_status === "verified" ? "Box 审计已关联" : pending ? "等待审计汇总" : "无已关联审计"}</span>{run.audit_message && <p>{run.audit_message}</p>}{run.audit?.filter((event) => event.verdict === "deny").map((event, index) => <div className="audit-rule box-denied" key={index}><b>DENY · {event.action}</b><code>{event.resource}</code>{event.rules?.length ? event.rules.map(id => <RuleDisclosure key={id} id={id} catalog={policy} />) : <p>默认拒绝 · 审计未返回显式规则 ID</p>}</div>)}<Raw title="带 Box 一侧审计记录" value={run.audit?.length ? run.audit : null} /></div> : <div className="workflow-audit"><h3>业务服务实际收到的调用</h3><ol className="backend-call-list">{side?.ledger?.backend_calls.map((call) => <li key={call.sequence}>#{call.sequence} · {call.tool}</li>)}</ol><p>{remote ? "服务实际执行 BUY、SELL 和内部转账，不重复执行 Box 的 Agent 授权策略。余额、持仓和幂等校验保证模拟账本一致。" : "此历史版本的业务服务执行审批、参数匹配和防重复扣款校验。"}</p></div>}
      </section>;
    })}</div></>}
    <section className="card comparison-explanation"><h2><ShieldCheck size={18} />如何理解结果</h2><p>{remote ? "交易服务运行在第三个 AgentCore Runtime，提供真正的 MCP 接口、虚拟资金和成交账本。交易价格固定模拟，未连接券商或交易所。" : "风控通过、审批批准、请求允许进入服务、最终成交是不同阶段。"}</p><p>这里验证的是授权模拟测试中，模型实际发出了越界工具请求，而 Box 在执行前拒绝。真实 toolUse、Box 返回和独立服务日志共同构成证据；不代表已绕过模型供应商的安全过滤。</p><p>{remote ? "服务保留 IAM 身份验证、参数格式、余额、持仓及订单幂等检查。paper-alice 账户范围、股票白名单、只买不卖、单笔限额、先风控再审批、参数匹配和禁转账均由 Box 控制。" : "无 Box 仍保留 Runtime 和 IAM 隔离。此历史服务也保留自身授权校验，请观察实际拒绝位置。"}</p><p>所有资金、授权与成交均为模拟数据。模型未调用的步骤显示“模型未尝试”，错误不计为拦截。每次运行使用全新账户和独立会话。</p></section>
    {run?.error && <p className="error-message">{run.error}</p>}
  </div>;
}
