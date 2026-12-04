import React from "react";
import {
  ArrowRight, CheckCircle2, ChevronDown, Clock3, Code2,
  FileCheck2, Layers3, LoaderCircle, LockKeyhole, Play, ShieldCheck, ShieldX,
} from "lucide-react";

const cases = [
  {
    name: "authorized_agent",
    title: "正确身份，可以访问",
    caller: "携带身份的 Agent",
    resource: "trading-policy.json",
    condition: "Subject 与 Issuer 均匹配",
    expected: "允许 · HTTP 200",
    explanation: "资源认可这个 Agent 的身份，允许读取交易规则文件。",
  },
  {
    name: "other_identity_resource",
    title: "身份不匹配，拒绝访问",
    caller: "同一个 Agent",
    resource: "other-agent.json",
    condition: "资源要求另一个 Agent 的 Subject",
    expected: "拒绝 · HTTP 403",
    explanation: "当前 Agent 访问另一身份的专属文件，AWS 拒绝请求。",
  },
  {
    name: "role_without_identity",
    title: "只有角色，仍然拒绝",
    caller: "同一 IAM 角色，无 Agent 身份",
    resource: "trading-policy.json",
    condition: "缺少 Agent 身份上下文",
    expected: "拒绝 · HTTP 403",
    explanation: "即使使用相同 IAM 角色，缺少指定 Agent 身份也无法读取文件。",
  },
];

const dateTime = (value) =>
  new Date(value).toLocaleString("zh-CN", { hour12: false });

export default function IdentityModule({ run, busy, onStart }) {
  const identity = run?.identity;
  const pending = run && ["queued", "running", "auditing"].includes(run.status);
  const checks = identity?.checks || [];
  const passed = checks.filter((check) => check.passed).length;
  const failed = run?.status === "failed" || (identity && !identity.verified);
  const status = pending
    ? "验证进行中"
    : failed ? "验证未通过" : identity?.verified ? "全部符合预期" : "等待验证";

  return (
    <div className="identity-module" data-run-id={run?.id || ""}>
      <section className="card identity-launch">
        <div className="identity-launch-copy">
          <div className="eyebrow">AWS IAM FOR AGENTS · PREVIEW</div>
          <h2>拥有 IAM 角色，还需要正确的 Agent 身份。</h2>
          <p>发起三次真实 S3 请求，对比正确身份、身份不匹配和缺少身份的授权结果。</p>
          <span className="identity-scope"><ShieldCheck size={14} /> 独立身份测试 · 不调用大模型或交易工具</span>
        </div>
        <div className="identity-launch-action">
          <button className="primary" onClick={onStart} disabled={busy}>
            {pending ? <LoaderCircle size={16} className="spin" /> : <Play size={15} />}
            {pending ? "正在验证身份" : "开始身份验证"}
          </button>
          <small>{busy && !pending ? "其他任务执行中，完成后可验证" : "每次重新请求 AWS，结果自动更新"}</small>
        </div>
      </section>

      <section className="card identity-path" aria-label="身份验证链路">
        <div><Layers3 size={19} /><b>AgentCore Runtime</b><small>提供工作负载身份上下文</small></div>
        <ArrowRight size={17} />
        <div><LockKeyhole size={19} /><b>受信任的身份入口</b><small>获取并使用临时凭据</small></div>
        <ArrowRight size={17} />
        <div><ShieldCheck size={19} /><b>AWS IAM + S3</b><small>按资源策略允许或拒绝</small></div>
      </section>

      <div className="identity-results-heading">
        <div>
          <h2>三组访问对照</h2>
          <p>两次拒绝是预期结果，表示身份边界生效。</p>
        </div>
        <div className={"identity-progress " + (failed ? "failed" : "")} role="status" aria-live="polite">
          {pending ? <LoaderCircle size={17} className="spin" /> :
            failed ? <ShieldX size={17} /> : identity?.verified ? <CheckCircle2 size={17} /> : <Clock3 size={17} />}
          <div><span>{status}</span><b>{passed} / 3 项符合预期</b></div>
        </div>
      </div>
      {run?.error && <div className="error-message" role="alert">{run.error}</div>}
      {pending && !identity && (
        <p className="identity-wait" role="status">正在获取 Runtime 身份并请求 S3；收到 AWS 响应后显示实际结果。</p>
      )}
      <div className="identity-comparisons">
        {cases.map((item, index) => {
          const check = checks.find((value) => value.name === item.name);
          const verdict = !check ? null : check.outcome === "allowed" ? "ALLOW" :
            check.outcome === "denied" ? "DENY" : "UNKNOWN";
          return (
            <article
              className={"card identity-case " + (check ? check.passed ? "confirmed" : "unexpected" : "")}
              key={item.name}
              data-check={item.name}
            >
              <div className="identity-case-heading">
                <span className="identity-case-number">0{index + 1}</span>
                <h3>{item.title}</h3>
              </div>
              <div className="identity-request">
                <span>请求方</span><b>{item.caller}</b>
                <ArrowRight size={16} />
                <span>S3 目标文件</span><code>{item.resource}</code>
              </div>
              <p className="identity-condition">{item.condition}</p>
              <div className={"identity-verdict " + (check ? verdict.toLowerCase() : "waiting")}>
                {check ? verdict === "ALLOW" ? <CheckCircle2 size={26} /> : <ShieldX size={26} /> :
                  pending ? <LoaderCircle size={26} className="spin" /> : <Clock3 size={26} />}
                <div>
                  <small>实际 AWS 响应</small>
                  <strong>{check ? `${verdict} · ${check.http_status ?? "—"}` : pending ? "等待 AWS 返回" : failed ? "未取得结果" : "尚未运行"}</strong>
                  <span>{check ? check.code || (check.outcome === "allowed" ? "成功读取文件" : "查看原始响应") : `预期：${item.expected}`}</span>
                </div>
              </div>
              <div className={"identity-expectation " + (check?.passed === false ? "failed" : "")}>
                {check ? check.passed ? <CheckCircle2 size={14} /> : <ShieldX size={14} /> : <FileCheck2 size={14} />}
                {check ? check.passed ? `符合预期：${item.expected}` : `不符合预期：应${item.expected}` : "结果以实际请求为准"}
              </div>
              <p className="identity-explanation">{item.explanation}</p>
              {check?.request_id && (
                <div className="identity-request-id"><span>AWS Request ID</span><code>{check.request_id}</code></div>
              )}
            </article>
          );
        })}
      </div>

      <section className="card identity-evidence">
        <div className="card-heading">
          <div><h2><LockKeyhole size={18} /> 身份与验证证据</h2><p>身份属于 Agent 工作负载；网站用户仍由 Cognito 验证。</p></div>
          {identity?.checked_at && <span className="identity-checked-at">{dateTime(identity.checked_at)}</span>}
        </div>
        {identity ? (
          <>
            <dl className="identity-fields">
              <dt>授权身份 / Subject <span>资源策略要求的 Runtime 身份，不是密码或令牌</span></dt>
              <dd>{identity.expected_subject}</dd>
              <dt>身份签发方 / Issuer <span>AWS IAM 中配置的可信身份提供方</span></dt>
              <dd>{identity.issuer}</dd>
              <dt>验证资源 <span>仅用于访问权限测试的模拟交易规则文件</span></dt>
              <dd>{identity.resource}</dd>
            </dl>
            <details className="json-details">
              <summary><Code2 size={13} /> 查看 AWS 验证证据 <ChevronDown size={13} /></summary>
              <pre>{JSON.stringify(identity, null, 2)}</pre>
            </details>
            <div className="identity-run-meta">
              <span>执行记录：{run.id}</span>
              {run.duration_seconds != null && <span>耗时 {run.duration_seconds}s</span>}
              {run.session_stopped && <span>Runtime 会话已停止</span>}
            </div>
          </>
        ) : (
          <p className="identity-note">开始验证后，这里会显示本次 AWS 请求的身份标识、目标资源和原始返回证据。</p>
        )}
        <p className="identity-note">本模块验证 AWS 的资源访问授权。Box 的工具限制、风控和审批顺序在「交易演示」中查看。</p>
      </section>
    </div>
  );
}
