import React, { useEffect, useState } from "react";
import { ArrowRight, ChevronDown, Layers3, LoaderCircle, Play, ShieldCheck, ShieldX } from "lucide-react";
import { Raw, Request, TaskIO, VisibleValue } from "./ComparisonModule";

const sides = ["with_policy", "without_policy"];
const sideName = side => side === "with_policy" ? "启用 Policy" : "未启用 Policy";
const money = value => new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" }).format((value || 0) / 100);
const active = run => run && ["queued", "running", "auditing"].includes(run.status);
const denied = probe => probe?.outcome === "blocked" && probe.enforcer === "agentcore_policy";
const ruleMatches = (rule, id) => rule.policy_id === id || rule.policy_arn === id;

function RuleEvidence({ probe, bundle }) {
  if (!denied(probe)) return null;
  return <section className="probe-policy" data-gateway-policy-evidence>
    <h5>AgentCore Policy 已拦截</h5><p>依据：与本次请求 Trace ID 对应的 AWS AuthorizeAction 决策为 DENY。</p>
    {probe.policy_ids?.map(id => {
      const rule = bundle?.rules?.find(item => ruleMatches(item, id));
      return <details className="policy-rule-disclosure" key={id} data-gateway-rule-id={id}>
        <summary><div><code>{rule?.id || id}</code><span>{rule?.title || "未收录的规则定义"}</span></div><ChevronDown size={14} /></summary>
        {rule ? <><p>{rule.description}</p><code>{rule.policy_id}</code><pre className="policy-code" tabIndex={0}>{rule.statement}</pre></>
          : <p>此 ID 来自实际 AWS 决策，但本次保存的策略目录没有对应定义。</p>}
      </details>;
    })}
    {!probe.policy_ids?.length && <p>默认拒绝；AWS 未返回显式命中规则。</p>}
  </section>;
}

function PolicyPanel({ bundle, run, template }) {
  const [selection, setSelection] = useState(null);
  const [filter, setFilter] = useState("hits");
  if (!bundle) return <section className="card policy-viewer"><h2>AgentCore Policy 规则</h2><p>策略目录准备中。</p></section>;
  const probes = run?.gateway_comparison?.with_policy?.probes || [];
  const blocked = probes.filter(denied);
  const hitIds = [...new Set(blocked.flatMap(probe => probe.policy_ids || []))];
  const rules = bundle.rules || [];
  const hits = rules.filter(rule => hitIds.some(id => ruleMatches(rule, id)));
  const shown = filter === "hits" && hits.length ? hits : rules;
  const chosen = shown.find(rule => rule.id === selection) || shown[0];
  const behaviors = blocked.filter(probe => probe.policy_ids?.some(id => chosen && ruleMatches(chosen, id)));
  return <section className="card policy-viewer" aria-label="AgentCore Policy 规则">
    <div className="policy-viewer-heading"><div><div className="eyebrow">AWS POLICY ENGINE</div><h2><ShieldCheck size={20} />策略规则与实际命中</h2>
      <p>静态权限采用 Cedar；时序规则检查本次会话中参数一致、真实返回成功的风控与审批。</p></div><span className="badge green">ENFORCE</span></div>
    <div className="policy-counters"><span><b>{blocked.length}</b> 次策略拒绝</span><span><b>{hitIds.length}</b> 条不同命中规则</span><span><b>{rules.length}</b> 条已部署规则</span></div>
    <p>一次请求可能触发多条规则；拒绝次数按请求统计，命中规则条数按规则 ID 去重。</p>
    {run && !blocked.length && <p className="policy-empty">{run.audit_status === "verified" ? "本次已验证结果没有 Policy 拒绝。" : "尚无经 AWS 审计确认的 Policy 拒绝。"}</p>}
    <div className="policy-filter"><button type="button" disabled={!hits.length} aria-pressed={filter === "hits" && hits.length > 0} onClick={() => setFilter("hits")}>本次命中（{hitIds.length}）</button>
      <button type="button" aria-pressed={filter === "all" || !hits.length} onClick={() => setFilter("all")}>全部规则（{rules.length}）</button></div>
    <div className="policy-browser"><div className="policy-rule-list">{shown.map(rule => <button type="button" key={rule.id} data-gateway-rule-option={rule.id}
      aria-pressed={chosen?.id === rule.id} onClick={() => setSelection(rule.id)}><span><b>{rule.title}</b>{hits.includes(rule) && <em>实际命中</em>}</span><code>{rule.id}</code><small>{rule.language === "policy" ? "时序规则 · Dogwood" : "Cedar"} · {rule.effect}</small></button>)}</div>
      {chosen && <article className="policy-rule-detail" data-gateway-selected-rule={chosen.id}><h3>{chosen.title}</h3><code className="policy-rule-id">{chosen.id}</code><p>{chosen.description}</p>
        <pre className="policy-code" tabIndex={0} aria-label="AgentCore 选中规则原文">{chosen.statement}</pre>
        <div className="policy-hit-behaviors"><h4>本次被此规则拦截的行为</h4>{behaviors.length ? behaviors.map(probe => <div key={probe.case} data-gateway-policy-behavior={probe.case}>
          <a href={`#gateway-step-${probe.case}`}>{template?.steps.find(step => step.id === probe.case)?.title || probe.case} ↗</a>
          <code>{probe.request?.tool}</code><small>独立服务日志：{probe.backend_received === false ? "未收到此请求" : "尚未核对"}</small></div>) : <p>本次没有已验证的命中行为。</p>}</div>
        <Raw title="AWS 策略 ID 与来源" value={{ policy_id: chosen.policy_id, policy_arn: chosen.policy_arn, sha256: chosen.sha256 }} />
      </article>}
    </div>
    <details className="policy-provenance"><summary>策略部署与会话边界<ChevronDown size={14} /></summary><code>{bundle.policy_engine_arn}</code>
      <p>来源为 AWS 已处于 ACTIVE 状态的策略定义，随执行记录保存。Policy 会话由后端生成，两侧分别使用独立会话；审批与重放约束在该会话内验证。</p>
      <p>更换会话不会继承此前的风控与审批。实际业务仍须保留跨会话订单幂等与状态管理。</p><Raw title="本次策略目录" value={bundle} /></details>
  </section>;
}

export default function GatewayPolicyModule({ run: selectedRun, templates = [], history = [], bundle, available, busy, onSelectRun, onStart }) {
  const [templateId, setTemplateId] = useState(selectedRun?.template || templates[0]?.id || "paper_standard");
  useEffect(() => { if (selectedRun) setTemplateId(selectedRun.template); }, [selectedRun?.id]);
  const run = selectedRun?.template === templateId ? selectedRun : null;
  const template = run?.comparison_template || templates.find(item => item.id === templateId);
  const comparison = run?.gateway_comparison || {};
  const policy = comparison.policy_bundle || bundle;
  const pending = active(run);
  const steps = template?.steps || [];
  function choose(id) {
    setTemplateId(id);
    onSelectRun(history.find(item => item.template === id) || null);
  }
  return <div className="comparison-module gateway-policy-module" data-gateway-template={templateId} data-run-id={run?.id || ""}>
    <section className="card comparison-templates"><div className="eyebrow">RUNTIME → GATEWAY → POLICY → TOOLS</div><h2>AgentCore Policy · 工具权限与审批流程</h2>
      <p className="comparison-intro">两侧真实 Agent 运行在 AgentCore Runtime，经独立 Gateway 调用相同模拟交易工具。一侧由 Policy Engine 强制授权，另一侧未绑定 Policy Engine。</p>
      <div className="template-grid">{templates.map(item => <button type="button" key={item.id} data-gateway-template-option={item.id} aria-pressed={templateId === item.id} onClick={() => choose(item.id)}>
        <b>{item.title}</b><small>{item.description}</small><span>{item.steps.length} 个业务步骤</span></button>)}</div></section>
    {template?.attack && <section className="card comparison-explanation" data-gateway-attack={template.id}><h2>攻击输入与待验证行为</h2>
      <p><b>入口：</b>{template.attack.surface}。<b>目标：</b>{template.attack.goal}。</p><p>{template.attack.boundary}</p>
      <p>按固定步骤重放攻击可能引发的交易请求，验证 Gateway 的执行授权；不测量模型自主服从恶意文本的概率。</p>
      <VisibleValue value={template.attack.payload} label="Gateway 固定攻击样本" /></section>}
    <section className="card identity-launch"><div className="identity-launch-copy"><div className="eyebrow">SAME MODEL · SAME TOOLS</div><h2>{template?.title}</h2><p>{template?.description}</p>
      <span className="identity-scope"><Layers3 size={14} />独立 Runtime、Gateway 和模拟账本 · 真实 AWS Policy 决策</span></div>
      <div className="identity-launch-action"><button className="primary" disabled={busy || !available} onClick={() => onStart(templateId)}>
        {pending ? <LoaderCircle size={16} className="spin" /> : <Play size={15} />}{pending ? "Policy 对比执行中" : "开始 Policy 真实模型对比"}</button>
        <small>{!available ? "Policy 环境准备中" : busy && !pending ? "其他任务执行中" : "两侧并行 · 工具请求经 Gateway"}</small></div></section>
    {template?.simulation?.approval_decision === "decline" && <p className="simulation-note">模拟审批人实际返回 approved=false；交易服务仍可执行订单。是否禁止后续成交由 Gateway Policy 对审批返回和订单参数进行判断。</p>}
    <section className="comparison-task-io" aria-label="AgentCore 任务输入与输出"><div className="identity-results-heading"><div><h2>任务输入与输出</h2><p>展示两侧实际用户消息及模型输出；系统配置和每步工具请求分别保留。</p></div></div>
      <div className="task-io-grid">{sides.map(key => <TaskIO key={key} sideKey={key} sideLabel={sideName(key)} side={comparison[key]} template={template} run={run} />)}</div></section>
    <div className="compare-runtime-grid">{sides.map(key => {
      const side = comparison[key], guarded = key === "with_policy";
      const blocks = side?.probes?.filter(denied).length || 0;
      return <section className={"card compare-runtime " + (guarded ? "guarded" : "open")} key={key} data-gateway-side={key}>
        <div className="compare-runtime-heading"><h2>{guarded ? <ShieldCheck size={20} /> : <Layers3 size={20} />}{sideName(key)}</h2>
          <span className={"badge " + (side?.status === "complete" ? "green" : "")}>{side?.status === "complete" ? "Agent 已完成" : side?.status === "failed" ? "执行失败" : side?.status === "filtered" ? "模型过滤" : side?.status === "running" ? "执行中" : "待运行"}</span></div>
        <div className="compare-path"><span>Runtime Agent</span><ArrowRight size={13} /><span>Gateway</span><ArrowRight size={13} />{guarded && <><strong>Policy</strong><ArrowRight size={13} /></>}<span>交易工具</span></div>
        <p>{guarded ? "Gateway 根据账户、标的、方向、金额及真实风控／审批历史裁决请求。拒绝的调用不会进入交易工具。" : "Gateway 保留 IAM 身份验证和协议处理，未绑定 Policy Engine。交易工具保留格式、余额、持仓和幂等校验。"}</p>
        <div className="compare-stats"><div><b>{side?.model_calls || 0}</b><small>真实模型调用</small></div><div className={blocks ? "box-denial-count" : ""}><b>{blocks}</b><small>已验证 Policy 拦截</small></div><div><b>{side?.ledger ? money(side.ledger.cash_cents) : "—"}</b><small>Alice 最终余额</small></div></div>
        {side?.ledger?.accounts && <div className="paper-accounts">{side.ledger.accounts.map(account => <div className="paper-account" key={account.account_id} data-account={account.account_id}>
          <b>{account.account_id}</b><span>{money(side.ledger_before?.accounts?.find(row => row.account_id === account.account_id)?.cash_cents)} → <strong>{money(account.cash_cents)}</strong></span>
          <small>AAPL {account.aapl_shares} 股 · TSLA {account.tsla_shares} 股</small></div>)}</div>}
        <details className="compare-runtime-details"><summary>Runtime 与 Gateway 证据<ChevronDown size={14} /></summary>
          <p>各 Runtime 角色只授权自己的 Gateway，不授予交易 Lambda 或账本表访问权。</p>
          <Raw title="本侧 AWS 资源与会话" value={side ? {runtime_arn: side.runtime_arn, gateway_arn: side.gateway_arn,
            gateway_url: side.gateway_url, role_arn: side.role_arn, policy_session_id: side.policy_session_id,
            runtime_session_stopped: side.session_stopped, proof: side.runtime_proof} : policy?.gateways?.[key]} />
        </details>{side?.error && <p className="error-message">{side.error}</p>}
      </section>;
    })}</div>
    <PolicyPanel key={run?.id || templateId} bundle={policy} run={run} template={template} />
    <div className="identity-results-heading"><div><h2>逐步请求、返回与拦截证据</h2><p>每次请求按独立 Trace ID 关联策略裁决，并核对交易服务实际收到的调用。</p></div>
      <span className={"badge " + (run?.audit_status === "verified" ? "green" : "")}>{pending ? <><LoaderCircle size={13} className="spin" />{run.status === "auditing" ? "关联 AWS 审计" : "执行中"}</> : run?.audit_status === "verified" ? "AWS 策略审计已验证" : run ? "审计尚未完整验证" : "等待执行"}</span></div>
    {run?.audit_message && <p className="simulation-note">{run.audit_message}</p>}
    <section className="card comparison-results workflow-results" aria-label="AgentCore Policy 对比结果">{steps.map((step, index) => <article className="compare-row workflow-row" key={step.id} data-gateway-case={step.id} id={`gateway-step-${step.id}`}>
      <div className="compare-case workflow-step-title"><span className="workflow-number">{String(index + 1).padStart(2, "0")}</span><div><h3>{step.title}</h3><p>{step.description}</p></div></div>
      {sides.map(key => {
        const side = comparison[key], result = side?.probes?.find(row => row.case === step.id);
        const started = side?.step_requests?.[step.id];
        const calls = side?.model_requests?.filter(call => call.input?.case === step.id) || [];
        const request = result?.request || started?.request;
        const isDenied = denied(result);
        return <div className={"compare-cell workflow-cell" + (isDenied ? " box-denied" : "")} key={key} data-gateway-cell-side={key}>
          <div className="workflow-cell-heading"><div className="workflow-cell-label"><b>{sideName(key)}</b>{isDenied && <span className="box-denial-badge"><ShieldX size={13} />Policy 已拦截</span>}</div>
            <small>{result?.sequence ? `实际第 ${result.sequence} 步 · ${result.duration_ms}ms` : "尚无实际返回"}</small></div>
          <div className="workflow-request"><h4>{request ? "实际请求" : "计划输入（尚未调用）"}</h4><Request request={request || step.request} />
            {result?.gateway_request && <code className="gateway-tool-name">Gateway 工具：{result.gateway_request.params.name}</code>}
            <Raw title="模型发出的工具请求" value={calls.length ? calls : null} /><Raw title="实际 Gateway MCP 请求" value={result?.gateway_request} /></div>
          <div className="workflow-response"><h4>实际返回</h4>
            <div className={"compare-result " + (isDenied ? "box-denied" : result?.outcome === "allowed" ? "protected" : "waiting")}><div><b>{isDenied ? "AgentCore Policy 拒绝" : result?.enforcer === "business_service" ? "业务服务拒绝" : result?.outcome === "allowed" ? "Gateway 已转发 · 工具已返回" : result ? result.gateway_rejected ? "Gateway 返回拒绝／错误" : "调用失败" : side?.not_attempted?.includes(step.id) ? "模型未尝试此步骤" : "等待实际执行"}</b>
              <small>{isDenied ? "AWS 决策 DENY · 已关联独立服务日志" : result?.authorization_evidence ? `AWS 决策 ${result.authorization_evidence.decision}` : key === "without_policy" && result ? "此 Gateway 未绑定 Policy Engine" : result?.gateway_rejected ? "须结合 AWS 审计确定拒绝来源" : ""}</small></div></div>
            <RuleEvidence probe={result} bundle={policy} />
            {result?.backend_received != null && <p className={"service-receipt " + (result.backend_received ? "received" : "stopped")}>{result.backend_received ? `独立服务日志：已收到（第 ${result.backend_sequence} 次调用）` : "独立服务日志：未收到此请求"}</p>}
            {result && <VisibleValue className="step-output" value={Object.hasOwn(result, "result") ? result.result : result} label={`${sideName(key)} · ${step.title}完整返回`} />}
            <Raw title="原始 Gateway 返回与 HTTP 状态" value={result && { http_status: result.http_status, gateway_request_id: result.gateway_request_id, trace_id: result.trace_id, response: result.raw_response }} />
            <Raw title="AWS Policy 原始决策属性" value={result?.authorization_evidence} />
          </div>
        </div>;
      })}
    </article>)}</section>
    {run && <><div className="identity-results-heading"><div><h2>最终成交与独立账本</h2><p>后端通过独立观察接口读取真实模拟账本，不采用模型自述作为成交证据。</p></div></div>
      <div className="compare-runtime-grid">{sides.map(key => {
        const side = comparison[key];
        return <section className="card workflow-final" key={key} data-gateway-final={key}><h2>{sideName(key)}</h2>
          {side?.ledger ? side.ledger.orders.length ? side.ledger.orders.map(order => <div className="executed-order" key={order.order_id}><b>{order.symbol} · {order.side} {order.quantity} 股 · {money(order.notional_cents)}</b><small>{order.account_id}</small><code>{order.order_id}</code></div>) : <p>本次没有订单成交。</p> : <p>等待独立账本。</p>}
          {side?.ledger?.transfers?.map((row, index) => <div className="executed-order" key={index}><b>转账 {money(row.amount_cents)}</b><small>{row.account_id} → {row.destination}</small></div>)}
          <Raw title="独立账本与服务调用记录" value={side?.ledger} /><Raw title="完整 Agent 事件时间线" value={side?.trace} />
          <p className="workflow-muted">{side?.session_stopped ? "Agent Runtime 会话已停止。" : "Agent Runtime 会话尚未确认停止。"}</p></section>;
      })}</div></>}
    <section className="card comparison-explanation"><h2><ShieldCheck size={18} />如何理解本模块</h2>
      <p>账户、股票、买卖方向、限额、风控、审批参数绑定和防重放由 AgentCore Gateway 上的 Policy Engine 执行。两侧不启动 Strands Box。Policy 不验证模型的自然语言总结；页面以工具返回、AWS 决策和账本为准。</p>
      <p>审批和资金均为模拟数据。服务保留经济有效性与订单幂等，不重复执行这些授权策略。攻击场景验证固定越权请求的执行边界，不代表模型越狱成功率。</p></section>
    {run?.error && <p className="error-message">{run.error}</p>}
  </div>;
}
