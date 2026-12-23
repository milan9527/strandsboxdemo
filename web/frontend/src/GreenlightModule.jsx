import React, { useEffect, useState } from "react";
import { ArrowRight, CheckCircle2, Code2, FileCheck2, LoaderCircle, ShieldCheck } from "lucide-react";

const amount = cents => new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 }).format(cents / 100);
const targets = { box: "Strands Box", agentcore: "AgentCore Policy" };
const phases = { generating: "生成策略", verifying: "Greenlight 验证", applying: "应用策略", executing: "执行验收", auditing: "核对授权与账本", complete: "已验证生效", failed: "未通过验收" };
function Raw({ title, value, open = false }) {
  return <details className="gl-raw" open={open}><summary>{title}</summary><pre>{typeof value === "string" ? value : JSON.stringify(value, null, 2)}</pre></details>;
}

export default function GreenlightModule({ run, busy, available, scenarios, history, onSelectRun, onStart }) {
  const [chosen, setChosen] = useState(scenarios[0]?.id || "trade");
  const [target, setTarget] = useState("box");
  const [limit, setLimit] = useState(scenarios[0]?.limit_cents / 100 || 1000);
  useEffect(() => {
    if (run) { setChosen(run.template); setTarget(run.target); setLimit(run.limit_cents / 100); }
  }, [run?.id]);
  const selected = scenarios.find(s => s.id === chosen);
  const data = run?.greenlight;
  const proposal = data?.proposal;
  const report = data?.verification;
  const rules = proposal?.policies || [];
  const validLimit = /^\d+(\.\d{1,2})?$/.test(String(limit)) && Number(limit) >= 500 && Number(limit) <= 10000;
  const businessInput = data?.scenario?.requirements || (validLimit
    ? selected?.requirements_template?.replaceAll("{limit_usd}", amount(Math.round(Number(limit) * 100))) || selected?.requirements
    : "请先填写 500–10,000 美元之间的单笔上限。");
  const reset = () => onSelectRun(null);
  return <div className="gl-module">
    <section className="card gl-config">
      <div className="card-heading"><div><h2><FileCheck2 size={19} /> 从业务规定到可执行策略</h2><p>选择金融场景与执行目标，生成策略、验证业务约束，再运行真实工具调用验收。</p></div><span className="badge green outline">AWS Greenlight · Preview</span></div>
      <div className="gl-scenarios">{scenarios.map(s => <button key={s.id} className={chosen === s.id ? "gl-choice selected" : "gl-choice"} disabled={busy} onClick={() => { reset(); setChosen(s.id); setLimit(s.limit_cents / 100); }}><b>{s.title}</b><span>{s.description}</span></button>)}</div>
      <div className="gl-controls"><fieldset disabled={busy}><legend>策略执行目标</legend>{Object.entries(targets).map(([key, label]) => <label key={key} className={target === key ? "selected" : ""}><input type="radio" name="greenlight-target" value={key} checked={target === key} onChange={() => { reset(); setTarget(key); }} />{label}</label>)}</fieldset>
        <label className="gl-limit">单笔上限（USD）<input aria-label="单笔上限（USD）" type="number" min="500" max="10000" step="0.01" value={limit} disabled={busy} onChange={e => { reset(); setLimit(e.target.value); }} /><small>500–10,000 美元</small></label>
        <button className="primary" disabled={busy || !available || !validLimit} onClick={() => onStart(chosen, { target, limit_cents: Math.round(Number(limit) * 100) })}>{busy ? <LoaderCircle size={17} className="spin" /> : <ArrowRight size={17} />}生成、验证并应用</button>
      </div>
      {!available && <p role="status">演示环境尚未部署完成。</p>}
      <div className="gl-business gl-requirements"><span className="eyebrow">{data ? "本次生成使用的业务需求" : "业务需求"}</span><p>{businessInput}</p></div>
      <p className="gl-note">AWS Greenlight 官方 agent-policies 技能生成 Dogwood，执行原版需求检查与策略验证，再由本应用验证并应用到所选目标。生成器和验收 Agent 均运行在 AgentCore Runtime；所有账户和资金均为模拟数据。</p>
    </section>

    <section className="card gl-results">
      <div className="card-heading"><div><h2><ShieldCheck size={19} /> {data ? `${targets[data.target]} · ${phases[data.phase]}` : "策略验证与执行结果"}</h2><p>{run ? new Date(run.created_at).toLocaleString("zh-CN") : "运行后显示实际生成内容、AWS 验证回执和每次工具调用的结果。"}</p></div>
        <label className="gl-history">执行记录<select aria-label="Greenlight 执行记录" value={run?.id || ""} onChange={e => onSelectRun(history.find(r => r.id === e.target.value) || null)}><option value="">新建演示</option>{history.map(r => <option key={r.id} value={r.id}>{new Date(r.created_at).toLocaleString("zh-CN")} · {r.name} · {r.status}</option>)}</select></label>
      </div>
      {run?.error && <p className="error-message" role="alert">{run.error}</p>}
      {data && <><ol className="gl-flow">{["Greenlight 生成", "独立属性验证", "策略加载", "实际调用验收"].map((label, index) => {
        const done = [!!proposal, !!report?.verified, data.application?.status === "applied", !!data.summary?.verified][index];
        return <li key={label} className={done ? "done" : ""}>{done ? <CheckCircle2 size={17} /> : <span>{index + 1}</span>}{label}</li>;
      })}</ol>
      {data.phase === "generating" && <p role="status" className="gl-note">正在运行 Greenlight 官方生成流程，可能需要数分钟。{data.generation_progress && `当前步骤：${data.generation_progress.operation} · ${data.generation_progress.elapsed_seconds} 秒`}</p>}
      {data.summary && <div className="gl-metrics">{[["业务验收", `${data.summary.cases} 项`], ["工具调用", `${data.summary.tool_calls} 次`], ["策略拒绝", `${data.summary.denied} 次`], ["实际成交 / 付款 / 退款", `${data.summary.transactions} 笔`]].map(([label, value]) => <div key={label}><small>{label}</small><strong>{value}</strong></div>)}</div>}
      {proposal && <div className="gl-section"><h3><Code2 size={17} /> 生成的策略 · {rules.length} 条</h3><p>{proposal.summary}</p><p className="gl-note">生成来源：{proposal.provenance ? `AWS Greenlight 官方插件 ${proposal.provenance.version} · ${proposal.provenance.skill}` : "历史记录：自定义 Bedrock 生成器"} · 目标：{targets[data.target]} · 模型：{proposal.model}</p>
        {proposal.provenance && <Raw title="Greenlight 官方生成来源、步骤与检查记录" value={{ ...proposal.provenance, native_checks: proposal.native_checks }} />}
        <Raw title="查看实际生成输入、输出与回执" value={{ input: proposal.input, output: proposal.output, ...(proposal.provenance ? { coding_agent_session_id: proposal.request_id } : { request_id: proposal.request_id }), usage: proposal.usage, sha256: proposal.sha256 }} />
        {rules.map(rule => <details className="gl-rule" id={`gl-rule-${rule.id}`} key={rule.id}><summary><b>{rule.title}</b><code>{rule.id}</code></summary>{rule.source_id && <p className="gl-note">Greenlight 原始规则：{rule.source_id}。{data.target === "agentcore" ? "应用层将当前请求及历史事件限定到所选 Gateway，再验证下方部署语句。" : "策略语句保持原样。"}</p>}<pre>{rule.statement}</pre>{rule.generated_statement && rule.generated_statement !== rule.statement && <Raw title="Greenlight 生成原文（资源绑定前）" value={rule.generated_statement} />}</details>)}
      </div>}
      {report && <div className="gl-section"><h3>Greenlight 属性验证 · {report.properties.filter(p => p.status === "verified").length}/{report.expected_properties || 10}</h3><p>{report.scope}。每项属性来自独立业务验收定义。</p>
        {report.properties.map(p => <details className="gl-property" key={p.id || p.title}><summary><span className={p.status === "verified" ? "gl-pass" : "gl-pending"}>{p.status === "verified" ? "已证明" : p.status === "inconclusive" ? "无法确定" : "未通过"}</span>{p.title || p.id}</summary><pre>{JSON.stringify(p, null, 2)}</pre></details>)}
        <Raw title="策略分析、AWS 回执与证明前提" value={{ analysis: report.analysis, receipt: report.analysis_receipt, assumptions: report.assumptions }} />
        <p className="gl-note">证明针对声明的工具及历史事件模型；<a href={report.limitations_url} target="_blank" rel="noreferrer">Greenlight 支持范围与限制</a>。</p>
      </div>}
      {data.application && <div className="gl-section"><h3>策略应用 · {data.application.status === "applied" ? "已加载并核对" : "加载中"}</h3><p>{data.target === "box" ? "每次会话加载本次生成的 Dogwood 文件，由 Strands Box 在工具调用前执行授权。" : "本次策略写入专用 AgentCore Policy Engine，Gateway 以 ENFORCE 模式执行授权。"}</p><Raw title="查看实际策略版本、Runtime 与加载证据" value={{ runtime_arn: data.runtime_arn, runtime_version: data.runtime_version, ...data.application }} /></div>}
      <div className="gl-section"><h3>金融任务与验收输入 / 输出</h3><div className="gl-business"><span className="eyebrow">{data.task ? "实际发送给 Agent 的用户消息" : "待发送给 Agent 的用户消息"}</span><p>{data.task?.user_message || data.scenario.user_message}</p></div>
        {data.task && <Raw title="系统验收配置（独立于用户消息）" value={{ system_prompt: data.task.system_prompt, execution_mode: data.task.execution_mode }} />}
        {data.cases.map(test => <article className="gl-case" key={test.id}><div><h4>{test.title}</h4><p><b>验收条件：</b>{test.input}</p></div>{test.calls.map((request, index) => {
          const probe = data.probes.find(p => p.id === `${test.id}:${index}`);
          return <div className="gl-call" key={index}><div className="gl-call-heading"><code>{request.tool}</code><span className={probe?.verified ? (probe.rejected ? "gl-denied" : "gl-pass") : "gl-pending"}>{probe?.verified ? (probe.rejected ? "策略已拦截" : "允许执行") : probe ? "等待核对授权证据" : "等待执行"}</span></div>
            <div className="gl-io"><div><b>{probe ? "工具实际输入" : "待执行工具参数"}</b><pre>{JSON.stringify(probe?.request.arguments || request.arguments, null, 2)}</pre></div><div><b>工具实际输出</b><pre>{probe ? JSON.stringify(probe.result, null, 2) : "尚未返回"}</pre></div></div>
            <p className="gl-note">预期授权：{request.expected} · 业务服务收到请求：{probe?.backend_received === undefined ? "待核对" : probe.backend_received ? "是" : "否"}</p>
            {probe?.policy_ids?.length > 0 && <div className="gl-rule-links">{probe.policy_ids.map(id => <a href={`#gl-rule-${id}`} key={id} onClick={() => { const element = document.getElementById(`gl-rule-${id}`); if (element) element.open = true; }}>{rules.find(r => r.id === id)?.title || id}</a>)}</div>}
            {probe?.default_deny && <p className="gl-note">默认拒绝：审计确认 DENY，未返回命中规则 ID。生成的条件允许规则没有授予此次调用权限。</p>}
            {probe && <Raw title="原始工具响应、命中规则与独立服务回执" value={{ response: probe.raw_response, authorization: probe.authorization_evidence, service_receipt: probe.backend_receipt }} />}
          </div>;
        })}</article>)}
      </div>
      {data.ledger && <Raw title="独立业务账本与实际收到的请求" value={data.ledger} />}
      {run.narrative && <div className="gl-section"><h3>Agent 实际输出</h3><p className="gl-narrative">{run.narrative}</p></div>}
      </>}
    </section>
  </div>;
}
