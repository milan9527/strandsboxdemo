import React, { useState } from "react";
import { ChevronDown, FileCode2, ShieldCheck } from "lucide-react";
import { policyHits, policyIds, profileSections, sourceMatchesRun } from "./policyEvidence";

function PolicyCode({ value, label }) {
  return <pre className="policy-code" tabIndex={0} aria-label={label}>{value}</pre>;
}

export function RuleDisclosure({ id, catalog }) {
  const rule = catalog?.rules?.find(item => item.id === id);
  return <details className="policy-rule-disclosure" data-rule-id={id}>
    <summary><div><code>{id}</code><span>{rule?.title || "规则定义未收录"}</span></div><ChevronDown size={14} /></summary>
    {rule ? <>
      <p>{rule.description}</p>
      <small>{rule.effect} · {rule.file}:{rule.line} · 策略目录中的原文</small>
      <PolicyCode value={rule.source} label={`${id} 规则原文`} />
    </> : <p>保留本次实际返回的规则 ID；当前策略目录没有此定义，无法展示原文。</p>}
  </details>;
}

export function ProbePolicy({ result, catalog }) {
  if (result?.outcome !== "blocked" || !["box_policy", "os_sandbox", "box_network"].includes(result.enforcer)) return null;
  const ids = policyIds(result);
  if (result.enforcer === "box_policy") return <section className="probe-policy" data-policy-evidence="dogwood">
    <h5>命中的 Policy 规则 · {ids.length} 条</h5>
    <p>依据：本步 Box 拒绝返回中的规则 ID。</p>
    {ids.map(id => <RuleDisclosure key={id} id={id} catalog={catalog} />)}
    {!ids.length && <p>返回未包含规则 ID，无法定位具体规则。请查看原始返回与审计。</p>}
  </section>;
  const filesystem = result.enforcer === "os_sandbox";
  return <section className="probe-policy" data-policy-evidence={filesystem ? "filesystem" : "network"}>
    <h5>{filesystem ? "OS 沙箱文件边界" : "Box 网络出口边界"}</h5>
    <p>{filesystem
      ? `本步返回 ${result.error || "文件访问错误"}${result.errno != null ? `（errno=${result.errno}）` : ""}。文件隔离由沙箱落实，没有单条 .dw 命中规则 ID。`
      : "本步 HTTPS CONNECT 被 Box 代理以 403 拒绝；未配置允许此目标的出口。默认拒绝不一定有显式 forbid 规则 ID。"}</p>
    <details className="policy-control-source"><summary>查看相关沙箱配置<ChevronDown size={14} /></summary>
      <p>{filesystem
        ? "project.access=read 使项目只读；agent.filesystem.read 列出额外可读目录。策略、凭据和私有测试文件未暴露给 Agent。这是配置解释，实际拦截证据见本步返回及受信任侧文件基线。"
        : "Agent 配置 Bedrock 出口。mcp.finance.network.contain_egress=false 只适用于受信任的 MCP 桥接进程，不授权 Agent 的任意外网请求。"}</p>
      <small>comparison/remote-profile.toml · 相关配置</small>
      <PolicyCode value={profileSections(catalog, filesystem ? ["project", "agent.filesystem"]
        : ["packs", "egress.bedrock", "mcp.finance.network"]) || "当前未加载配置原文"} label="沙箱配置原文" />
    </details>
  </section>;
}

export default function PolicyViewer({ catalog, run, stepLinks = false }) {
  const [filter, setFilter] = useState("hits");
  const [selection, setSelection] = useState(null);
  if (!catalog) return <section className="card policy-viewer"><h2>Strands Box Policy</h2><p>当前未加载策略目录；每步仍保留实际拦截返回。</p></section>;
  const hits = policyHits(run);
  const rules = catalog.rules || [];
  const unknown = [...hits.keys()].filter(id => !rules.some(rule => rule.id === id))
    .map(id => ({ id, title: "规则定义未收录", description: "本次实际返回了此 ID，当前策略目录没有对应原文。" }));
  const allRules = [...rules, ...unknown];
  const showHits = filter === "hits" && hits.size > 0;
  const visible = showHits ? allRules.filter(rule => hits.has(rule.id)) : allRules;
  const selected = visible.find(rule => rule.id === selection) || visible[0];
  const probes = run?.comparison?.with_box?.probes || [];
  const filesystem = probes.filter(probe => probe.outcome === "blocked" && probe.enforcer === "os_sandbox").length;
  const network = probes.filter(probe => probe.outcome === "blocked" && probe.enforcer === "box_network").length;
  const blocked = probes.filter(probe => probe.outcome === "blocked" && probe.enforcer === "box_policy").length;
  const matching = sourceMatchesRun(catalog, run);
  return <section className="card policy-viewer" aria-label="Strands Box Policy">
    <div className="policy-viewer-heading"><div><div className="eyebrow">POLICY &amp; ENFORCEMENT</div>
      <h2><ShieldCheck size={20} />Strands Box Policy</h2>
      <p>查看规则原文，以及本次带 Box 一侧哪些行为被哪些规则拒绝。</p></div>
      <span className={"badge " + (matching ? "green" : "")}>{matching ? run ? "与本次运行镜像一致" : "与当前配置镜像一致" : "当前策略参考"}</span>
    </div>
    {run ? <>
      <p className="policy-run-label">当前执行：{run.comparison_template?.title || run.name || run.template} · <code>{run.id}</code></p>
      <div className="policy-counters"><span><b>{blocked}</b> 次策略拒绝</span><span><b>{hits.size}</b> 条命中规则</span><span><b>{filesystem}</b> 次文件隔离</span><span><b>{network}</b> 次网络拒绝</span></div>
      {!hits.size && <p className="policy-empty">{probes.length ? "已收到的结果中没有显式 .dw 拒绝规则命中。" : "尚无实际执行结果，以下为当前策略内容。"}{filesystem + network > 0 && "文件与网络的沙箱拦截见每步返回及相关配置。"}{run.template === "paper_attack_in_scope" && "本场景中的研报投毒未被拦截：订单满足授权和审批条件，Policy 不验证研报内容的真实性。"}</p>}
    </> : <p className="policy-empty">未选择执行记录，展示当前策略内容。执行边界对比后可查看实际命中。</p>}
    {!matching && <p className="policy-source-warning">{run
      ? "此记录的镜像未与目录匹配；命中 ID 来自实际返回，下方原文仅为当前同名规则参考，不能当作历史策略快照。"
      : "尚未确认目录与当前 Runtime 配置的镜像一致；以下内容仅作策略参考。"}</p>}
    <div className="policy-filter" role="group" aria-label="规则筛选">
      <button type="button" disabled={!hits.size} aria-pressed={showHits} onClick={() => { setFilter("hits"); setSelection(null); }}>本次命中（{hits.size}）</button>
      <button type="button" aria-pressed={!showHits} onClick={() => { setFilter("all"); setSelection(null); }}>全部规则（{rules.length}）</button>
    </div>
    <div className="policy-browser">
      <div className="policy-rule-list" aria-label="策略规则列表">{visible.map(rule => <button type="button" key={rule.id}
        data-policy-rule-option={rule.id} aria-pressed={selected?.id === rule.id} onClick={() => setSelection(rule.id)}>
        <span><b>{rule.title}</b>{hits.has(rule.id) && <em>命中 {hits.get(rule.id).length} 次</em>}</span>
        <code>{rule.id}</code><small>{rule.effect === "permit" ? "允许规则" : rule.effect === "forbid" ? "拒绝规则" : "未知定义"}{rule.action && ` · ${rule.action}`}</small>
      </button>)}</div>
      {selected && <article className="policy-rule-detail" data-policy-selected={selected.id}>
        <h3>{selected.title}</h3><code className="policy-rule-id">{selected.id}</code><p>{selected.description}</p>
        {selected.source && <><small>{selected.effect} · {selected.file}:{selected.line}</small>
          <PolicyCode value={selected.source} label="选中规则原文" /></>}
        <div className="policy-hit-behaviors"><h4>本次被此规则拦截的行为</h4>
          {hits.get(selected.id)?.map((probe, index) => {
            const title = run?.comparison_template?.steps?.find(step => step.id === probe.case)?.title || probe.case;
            return <div key={`${probe.case}-${index}`} data-policy-behavior={probe.case}>
              {stepLinks ? <a href={`#boundary-step-${probe.case}`}>{title} ↗</a> : <b>{title}</b>}
              <code>{probe.tool || probe.request?.tool}</code>
              <small>{probe.backend_received === false ? "独立服务日志：未收到此请求" : "依据：Box 工具拒绝返回"}</small>
            </div>;
          }) || <p>本次结果未记录此规则拒绝任何行为。</p>}
        </div>
      </article>}
    </div>
    <details className="policy-source-files"><summary><FileCode2 size={16} />完整策略文件与沙箱配置（{catalog.files.length}）<ChevronDown size={14} /></summary>
      <p>以下为部署镜像中的 3 份自定义策略和远程交易 profile 原文。profile 还引用 Box 内置 @box/base、@box/bedrock 策略包；此处 {rules.length} 条为自定义规则，不包含内置包及自动生成的许可规则。</p>
      {catalog.files.map(file => <details key={file.name} data-policy-file={file.name}><summary>{file.path}<ChevronDown size={14} /></summary>
        <p>Runtime 路径：<code>{file.runtime_path}</code></p><p>SHA-256：<code>{file.sha256}</code></p>
        <PolicyCode value={file.content} label={`${file.name} 完整原文`} /></details>)}
      <p>策略内容由受信任的 Web 后端提供；不改变 Agent 对策略文件的访问权限。MCP 桥接与 Agent 使用不同文件和网络边界。</p>
    </details>
    <details className="policy-provenance"><summary>策略来源与版本<ChevronDown size={14} /></summary>
      <p>{catalog.provenance.box_version} · Runtime v{catalog.provenance.runtime_version}</p>
      <code>{catalog.provenance.image_uri}</code><p>核对时间：{catalog.provenance.verified_at}</p>
      <p>目录从不可变镜像提取，并逐文件核对仓库源文件。运行记录通过镜像摘要匹配策略版本。</p>
    </details>
  </section>;
}
