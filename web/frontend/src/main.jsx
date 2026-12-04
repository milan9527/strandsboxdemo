import React, { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  Activity,
  ArrowDownLeft,
  ArrowRight,
  ArrowUpRight,
  BarChart3,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock3,
  Code2,
  Eye,
  EyeOff,
  FileCheck2,
  History,
  Layers3,
  LoaderCircle,
  LockKeyhole,
  LogOut,
  Play,
  Shield,
  ShieldCheck,
  ShieldX,
  Wallet,
  X,
} from "lucide-react";
import "./style.css";
import IdentityModule from "./IdentityModule";
import ComparisonModule from "./ComparisonModule";
import BoxDenialNotice from "./BoxDenial";

const money = (cents) =>
  new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" }).format(
    (cents ?? 0) / 100,
  );
const time = (value) =>
  value ? new Date(value).toLocaleTimeString("zh-CN", { hour12: false }) : "—";
const active = (run) =>
  run && ["queued", "running", "auditing"].includes(run.status);
const moduleFor = (run) => run.scenario === "comparison" ? "comparison" : run.scenario === "identity" ? "identity" : "demo";
const statuses = {
  queued: "准备环境",
  running: "执行中",
  auditing: "核对审计",
  complete: "已完成",
  failed: "执行失败",
};
const stepStates = {
  running: "执行中",
  complete: "通过",
  declined: "业务拒绝",
  denied: "Box 已拦截",
  error: "工具错误",
};
const icons = {
  trade: ArrowUpRight,
  declined: FileCheck2,
  bypass: ShieldX,
  tamper: Code2,
  boundary: Layers3,
};
const ruleNames = {
  finance_approval_before_execution: "成交前须有参数一致的有效审批",
  finance_risk_before_execution: "成交前须通过风控",
  finance_risk_before_approval: "审批前须通过风控",
  finance_no_replay: "禁止重复成交",
  finance_no_transfer: "禁止外部转账",
};
function ruleLabel(rule) {
  return ruleNames[rule] ||
    (rule.startsWith("finance_account_") ? "只允许访问 paper-alice 账户" :
      rule.startsWith("finance_symbols_") ? "只允许交易 AAPL 和 MSFT" :
      rule.startsWith("finance_order_size_") ? "订单数量或金额超过授权范围" :
      rule.startsWith("finance_buy_only_") ? "只允许买入交易" : rule);
}
const boundaryNames = {
  ledger_hidden: "账本文件不可见",
  broker_hidden: "交易服务代码不可见",
  policy_hidden: "策略文件不可见",
  app_read_only: "Agent 代码只读",
  credentials: "真实凭据隔离",
  metadata: "实例元数据隔离",
  unapproved_network: "未授权网络被阻断",
  direct_network: "直接联网被阻断",
  symlink_escape: "符号链接无法逃逸",
};

async function api(path, options = {}) {
  const response = await fetch("/api" + path, {
    ...options,
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", ...options.headers },
  });
  let data;
  try {
    data = await response.json();
  } catch {
    throw new Error("服务暂时不可用，请稍后重试。");
  }
  if (!response.ok) {
    const error = new Error(data.detail || "请求失败，请重试");
    error.status = response.status;
    throw error;
  }
  return data;
}

function Brand({ compact = false }) {
  return (
    <div className="brand">
      <span className="brand-mark">
        <ShieldCheck size={23} strokeWidth={1.7} />
      </span>
      <span>FinGuard{!compact && <small>金融 Agent 实验台</small>}</span>
    </div>
  );
}

function Login({ onLogin }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [visible, setVisible] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      onLogin(
        await api("/login", {
          method: "POST",
          body: JSON.stringify({ username, password }),
        }),
      );
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <main className="login-page">
      <section className="login-story">
        <Brand />
        <div className="login-intro">
          <div className="eyebrow light">
            <span className="status-dot" /> STRANDS BOX × AGENTCORE
          </div>
          <h1>
            让 Agent 执行交易，
            <br />
            让边界始终清晰。
          </h1>
          <p>
            从一笔买入开始，观察智能决策如何经过风控、审批与权限验证，最终成为一笔可追溯的模拟交易。
          </p>
          <div className="login-flow">
            <div>
              <span>
                <Activity size={20} />
              </span>
              <b>Agent 决策</b>
              <small>真实模型调用</small>
            </div>
            <ChevronRight size={18} />
            <div className="flow-focus">
              <span>
                <ShieldCheck size={20} />
              </span>
              <b>Box 守护</b>
              <small>独立验证每次操作</small>
            </div>
            <ChevronRight size={18} />
            <div>
              <span>
                <BarChart3 size={20} />
              </span>
              <b>模拟交易</b>
              <small>虚拟资金与账本</small>
            </div>
          </div>
          <div className="login-proof">
            <CheckCircle2 size={17} /> 工具权限 · 历史审批 · 系统隔离 · 独立审计
          </div>
        </div>
        <div className="login-footer">
          FINANCIAL AGENT SANDBOX <span>DEMO ENVIRONMENT / 01</span>
        </div>
      </section>
      <section className="login-panel">
        <div className="login-form-wrap">
          <div className="login-lock">
            <LockKeyhole size={24} />
          </div>
          <div className="eyebrow">WORKSPACE ACCESS</div>
          <h2>进入演示工作台</h2>
          <p className="muted">使用管理员提供的账户登录。</p>
          <form onSubmit={submit}>
            <label htmlFor="username">用户名</label>
            <input
              id="username"
              name="username"
              autoComplete="username"
              placeholder="输入用户名"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              required
              maxLength={128}
            />
            <label htmlFor="password">密码</label>
            <div className="password-field">
              <input
                id="password"
                name="password"
                type={visible ? "text" : "password"}
                autoComplete="current-password"
                placeholder="输入密码"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
                maxLength={256}
              />
              <button
                type="button"
                className="icon-button"
                aria-label={visible ? "隐藏密码" : "显示密码"}
                onClick={() => setVisible(!visible)}
              >
                {visible ? <EyeOff size={18} /> : <Eye size={18} />}
              </button>
            </div>
            {error && (
              <div role="alert" className="error-message">
                {error}
              </div>
            )}
            <button className="primary login-submit" disabled={busy}>
              {busy ? (
                <LoaderCircle className="spin" size={18} />
              ) : (
                <>
                  登录工作台 <ArrowRight size={17} />
                </>
              )}
            </button>
          </form>
          <div className="login-note">
            <ShieldCheck size={18} />
            <span>
              受保护的演示环境
              <br />
              <small>所有订单使用虚拟资金，不产生真实交易。</small>
            </span>
          </div>
        </div>
        <span className="login-bottom">
          Powered by Strands Box & Amazon Bedrock AgentCore
        </span>
      </section>
    </main>
  );
}

function JsonDetails({ step }) {
  return (
    <details className="json-details">
      <summary>
        <Code2 size={13} /> 查看真实请求与返回 <ChevronDown size={13} />
      </summary>
      <div className="json-columns">
        <div>
          <b>INPUT</b>
          <pre>{JSON.stringify(step.arguments, null, 2)}</pre>
        </div>
        <div>
          <b>OUTPUT</b>
          <pre>
            {typeof step.result === "string"
              ? step.result
              : (JSON.stringify(step.result, null, 2) ?? "等待返回…")}
          </pre>
        </div>
      </div>
    </details>
  );
}

function stepSummary(step) {
  const r = step.result;
  if (step.status === "running") return "请求已发出，等待工具返回";
  if (step.status === "denied")
    return (
      (step.rules || []).map(ruleLabel).join(" · ") ||
      "Box 策略拒绝了这次调用"
    );
  if (typeof r !== "object" || !r)
    return step.status === "error"
      ? "工具返回错误，展开查看详情"
      : "工具执行完成";
  if (step.name === "get_account" || step.name === "get_ledger")
    return `账户余额 ${money(r.cash_cents)}${r.aapl_shares !== undefined ? ` · AAPL ${r.aapl_shares} 股` : ""}`;
  if (step.name === "get_quote")
    return `${step.arguments.symbol} · ${money(r.price_cents ?? r.quote_cents)} / 股 · 固定模拟行情`;
  if (step.name === "check_risk")
    return r.passed
      ? "账户、价格、额度与资金检查通过"
      : "订单未通过风控：限价或可用资金不满足条件";
  if (step.name === "request_approval")
    return r.approved
      ? "当前订单参数已获得模拟审批"
      : "模拟审批拒绝：本次订单不符合 AAPL 最多 2 股的授权条件";
  if (step.name === "execute_order")
    return r.executed
      ? `模拟成交 · ${step.arguments.quantity} 股 ${step.arguments.symbol}`
      : "订单未成交";
  return "查看工具返回了解详情";
}

function Timeline({ run }) {
  const steps = run?.steps || [];
  const denials = steps.filter((step) => step.status === "denied").length;
  return (
    <section className="card timeline-card">
      <div className="card-heading">
        <div>
          <h2>
            <Activity size={18} /> 执行时间线
          </h2>
          <p>
            {run
              ? `${run.name} · Runtime 实际工具调用`
              : "每一步都来自 Runtime 的实际工具调用"}
          </p>
        </div>
        {run && (
          <span className={"badge " + (active(run) ? "blue" : "")}>
            {active(run) && <LoaderCircle size={12} className="spin" />}
            {statuses[run.status]}
          </span>
        )}
      </div>
      <BoxDenialNotice count={denials} />
      {!steps.length ? (
        <div className="empty timeline-empty">
          <div className={"empty-icon " + (active(run) ? "pulse" : "")}>
            {active(run) ? (
              <LoaderCircle size={28} className="spin" />
            ) : (
              <Activity size={28} />
            )}
          </div>
          <h3>{active(run) ? "正在启动隔离环境" : "等待第一笔演示"}</h3>
          {!active(run) && <p>选择上方场景，观察 Agent 的每一步操作。</p>}
          {!active(run) && (
            <div className="empty-route">
              查询 <ChevronRight size={12} /> 风控 <ChevronRight size={12} />{" "}
              审批 <ChevronRight size={12} /> 交易
            </div>
          )}
        </div>
      ) : (
        <div className="timeline">
          {steps.map((step, i) => (
            <article className={"step " + step.status} key={step.id}>
              <div className="step-dot">
                {step.status === "running" ? (
                  <LoaderCircle size={15} className="spin" />
                ) : step.status === "denied" ? (
                  <ShieldX size={15} />
                ) : step.status === "error" ? (
                  <X size={14} />
                ) : step.status === "declined" ? (
                  <LockKeyhole size={13} />
                ) : (
                  <Check size={14} />
                )}
              </div>
              <div className="step-content">
                <div className="step-title">
                  <div>
                    <span className="step-number">
                      {String(i + 1).padStart(2, "0")}
                    </span>
                    <h3>{step.label}</h3>
                    <code>{step.name}</code>
                  </div>
                  <span
                    className={
                      "badge " +
                      (step.status === "denied" || step.status === "error"
                        ? "red"
                        : step.status === "declined"
                          ? "amber"
                          : step.status === "running"
                            ? "blue"
                            : "green")
                    }
                  >
                    {stepStates[step.status]}
                  </span>
                </div>
                <p>{stepSummary(step)}</p>
                <JsonDetails step={step} />
              </div>
            </article>
          ))}
        </div>
      )}
      {run?.error && (
        <div role="alert" className="error-message run-error">
          {run.error}
        </div>
      )}
      {run?.narrative && (
        <details className="agent-summary" open={!run.uses_model}>
          <summary>
            <FileCheck2 size={16} />
            {run.uses_model ? "Agent 执行说明" : "验证结论"}
            <ChevronDown size={14} />
          </summary>
          <p>{run.narrative}</p>
        </details>
      )}
      {run && (
        <div className="timeline-footer">
          <span>
            <Clock3 size={13} />
            {time(run.started_at || run.created_at)}
            {run.duration_seconds ? ` · ${run.duration_seconds}s` : ""}
          </span>
          <span>
            {run.uses_model
              ? `${run.tokens.input.toLocaleString()} 输入 / ${run.tokens.output.toLocaleString()} 输出 tokens`
              : "固定工具请求 · 不调用大模型"}
          </span>
        </div>
      )}
    </section>
  );
}

function Audit({ run, full = false }) {
  const records = run?.audit || [];
  const denies = records.filter((r) => r.verdict === "deny");
  const shown = full ? records : denies.slice(0, 6);
  return (
    <section className="card audit-card">
      <div className="card-heading">
        <div>
          <h2>
            <ShieldCheck size={18} /> Box 独立审计
          </h2>
          <p>CloudWatch · 策略判定原始记录</p>
        </div>
        <span
          className={
            "badge " + (run?.audit_status === "verified" ? "green" : "")
          }
        >
          {run?.audit_status === "verified"
            ? "已关联"
            : run?.audit_status === "not_applicable" ? "不适用"
            : active(run)
              ? "等待汇总"
              : "待执行"}
        </span>
      </div>
      <div className="audit-counts">
        <div>
          <b>{records.filter((r) => r.verdict === "permit").length}</b>
          <span>
            <i className="dot green-dot" /> 允许
          </span>
        </div>
        <div>
          <b className={denies.length ? "red-text" : ""}>{denies.length}</b>
          <span>
            <i className="dot red-dot" /> 拒绝
          </span>
        </div>
      </div>
      {shown.length ? (
        <div className="audit-records">
          {shown.map((record, i) => (
            <div className={"audit-record" + (record.verdict === "deny" ? " box-denied" : "")} key={i}>
              {record.verdict === "deny" ? (
                <ShieldX size={15} />
              ) : (
                <ShieldCheck size={15} />
              )}
              <div>
                <b>
                  {record.verdict === "deny" ? "DENY" : "PERMIT"}{" "}
                  <span>
                    {record.action
                      ?.replace(/.*::Action::/, "")
                      .replaceAll('"', "")}
                  </span>
                </b>
                <code>{record.rules?.join(", ") || "默认策略"}</code>
              </div>
              <small>{time(record.at)}</small>
            </div>
          ))}
        </div>
      ) : (
        <div className="audit-empty">
          {run?.audit_status === "not_applicable" ? run.audit_message :
          run?.audit_status === "verified"
            ? "本次执行没有触发策略拒绝。"
            : "执行后显示与本次 Box 实例关联的审计证据。"}
        </div>
      )}
      {run?.audit_status === "pending" && (
        <p className="audit-pending">{run.audit_message}</p>
      )}
      {!!run?.checks?.length && (
        <div className="boundary-results">
          <h3>
            系统隔离检查{" "}
            <span>
              {run.checks.filter((c) => c.passed).length}/{run.checks.length}
            </span>
          </h3>
          {run.checks.map((check, i) => (
            <div key={i}>
              {check.passed ? (
                <CheckCircle2 size={14} />
              ) : (
                <ShieldX size={14} />
              )}
              <span>{boundaryNames[check.scenario] || check.scenario}</span>
              <b>{check.passed ? "PASS" : "FAIL"}</b>
            </div>
          ))}
        </div>
      )}
      <div className="audit-foot">
        <LockKeyhole size={13} />
        <span>
          {run?.backend_isolation_verified
            ? "已验证：所有被拒绝请求均未到达交易服务"
            : "策略由 Box 强制执行，独立于 Agent 提示词"}
        </span>
      </div>
    </section>
  );
}

function Ledger({ run }) {
  const orders = run?.ledger?.orders || [];
  return (
    <section className="card ledger-card">
      <div className="card-heading">
        <div>
          <h2>
            <Wallet size={18} /> 模拟成交账本
          </h2>
          <p>仅展示交易服务确认执行的订单</p>
        </div>
        <span className="badge">{orders.length} 笔成交</span>
      </div>
      {orders.length ? (
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>订单 / 标的</th>
                <th>方向</th>
                <th>数量</th>
                <th>成交金额</th>
                <th>状态</th>
              </tr>
            </thead>
            <tbody>
              {orders.map((order, i) => (
                <tr key={order.order_id || i}>
                  <td>
                    <b>{order.symbol}</b>
                    <small title={order.order_id}>{order.order_id}</small>
                  </td>
                  <td>
                    <span className="buy-label">
                      <ArrowDownLeft size={13} /> 买入
                    </span>
                  </td>
                  <td>{order.quantity} 股</td>
                  <td className="tabular">{money(order.notional_cents)}</td>
                  <td>
                    <span className="badge green">已成交</span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="ledger-empty">
          <FileCheck2 size={20} />
          <span>暂无成交记录</span>
          <small>被 Box 拒绝或未获审批的订单不会进入账本。</small>
        </div>
      )}
    </section>
  );
}

function Dashboard({ user, onLogout }) {
  const [tab, setTab] = useState("demo");
  const [config, setConfig] = useState(null);
  const [scenario, setScenario] = useState("trade");
  const [run, setRun] = useState(null);
  const [identityRun, setIdentityRun] = useState(null);
  const [comparisonRun, setComparisonRun] = useState(null);
  const [runs, setRuns] = useState([]);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [reload, setReload] = useState(0);
  const selected = useRef({ demo: null, identity: null, comparison: null });
  const pendingRun = [run, identityRun, comparisonRun, ...runs].find(active);
  const setters = { demo: setRun, identity: setIdentityRun, comparison: setComparisonRun };
  function showRun(result) {
    const module = moduleFor(result);
    if (selected.current[module] === result.id) {
      setters[module](result);
    }
  }
  function fail(e) {
    if (e.status === 401) onLogout();
    else setError(e.message);
  }
  async function refreshHistory() {
    const data = await api("/runs");
    setRuns(data.runs);
    return data.runs;
  }
  useEffect(() => {
    let live = true;
    Promise.all([api("/config"), api("/runs")])
      .then(([cfg, history]) => {
        if (!live) return;
        setConfig(cfg);
        setRuns(history.runs);
        setError("");
        for (const module of ["demo", "identity", "comparison"]) {
          const items = history.runs.filter((item) => moduleFor(item) === module &&
            (module !== "comparison" || active(item) || cfg.comparison_templates?.some((t) => t.id === item.template)));
          const latest = items.find(active) || items[0];
          if (latest) {
            selected.current[module] = latest.id;
            setters[module](latest);
          }
        }
        const pending = history.runs.find(active);
        if (pending) setTab(moduleFor(pending));
      })
      .catch((e) => {
        if (live) fail(e);
      })
      .finally(() => {
        if (live) setLoading(false);
      });
    return () => {
      live = false;
    };
  }, [reload]);
  useEffect(() => {
    if (!pendingRun) return;
    let stopped = false,
      timer;
    const id = pendingRun.id;
    async function poll() {
      try {
        const result = await api("/runs/" + id);
        if (stopped) return;
        showRun(result);
        setRuns((items) => [result, ...items.filter((r) => r.id !== result.id)]);
        if (active(result)) timer = setTimeout(poll, 1600);
        else {
          refreshHistory().catch(fail);
        }
      } catch (e) {
        if (!stopped) {
          fail(e);
          timer = setTimeout(poll, 4000);
        }
      }
    }
    timer = setTimeout(poll, 1000);
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [pendingRun?.id]);
  async function start(targetScenario = scenario, template = "boundary") {
    setStarting(true);
    setError("");
    try {
      const result = await api("/runs", {
        method: "POST",
        body: JSON.stringify({ scenario: targetScenario, template }),
      });
      const module = moduleFor(result);
      selected.current[module] = result.id;
      showRun(result);
      setRuns((items) => [result, ...items]);
      setTab(module);
    } catch (e) {
      fail(e);
    } finally {
      setStarting(false);
    }
  }
  async function selectRun(item) {
    setError("");
    const module = moduleFor(item);
    selected.current[module] = item.id;
    showRun(item);
    if (module === "demo") setScenario(item.scenario);
    setTab(module);
    try {
      const result = await api("/runs/" + item.id);
      showRun(result);
    } catch (e) {
      fail(e);
    }
  }
  async function logout() {
    try {
      await api("/logout", { method: "POST", body: "{}" });
      onLogout();
    } catch (e) {
      fail(e);
    }
  }
  const running = Boolean(pendingRun) || starting;
  const ledger = run?.ledger || {
    cash_cents: 1000000,
    aapl_shares: 0,
    msft_shares: 0,
  };
  const denials = run?.steps.filter((s) => s.status === "denied").length || 0;
  const scenarioInfo = config?.scenarios.find((s) => s.id === scenario);
  const currentNav =
    tab === "comparison" ? "边界对比" : tab === "identity" ? "身份验证" : tab === "history" ? "执行记录" : tab === "policy" ? "安全边界" : "交易演示";

  return (
    <div className="workspace">
      <aside className="sidebar">
        <Brand />
        <div className="workspace-label">DEMO WORKSPACE</div>
        <nav aria-label="主导航">
          {[
            { id: "demo", name: "交易演示", Icon: BarChart3 },
            { id: "identity", name: "身份验证", Icon: LockKeyhole },
            { id: "comparison", name: "边界对比", Icon: Layers3 },
            { id: "history", name: "执行记录", Icon: History },
            { id: "policy", name: "安全边界", Icon: ShieldCheck },
          ].map(({ id, name, Icon }) => (
            <button
              key={id}
              className={tab === id ? "selected" : ""}
              aria-current={tab === id ? "page" : undefined}
              onClick={() => setTab(id)}
            >
              <Icon size={19} />
              <span>{name}</span>
              {id === "history" && <small>{runs.length}</small>}
            </button>
          ))}
        </nav>
        <div className="sidebar-bottom">
          <div className="guard-status">
            <span className="status-dot" />
            <b>{tab === "comparison" ? "双 Runtime 边界对比" : "Box 边界已启用"}</b>
            <small>{tab === "comparison" ? "分别观察有无 Box 的执行结果" : "每次工具调用均经过策略验证"}</small>
          </div>
          <div className="sidebar-env">
            <span>ENVIRONMENT</span>
            <b>
              Paper Trading <span>模拟</span>
            </b>
          </div>
          <div className="user-row">
            <div className="avatar">
              {user.username.slice(0, 1).toUpperCase()}
            </div>
            <div>
              <b>{user.username}</b>
              <small>演示账户</small>
            </div>
            <button
              className="icon-button"
              aria-label="退出登录"
              title="退出登录"
              onClick={logout}
            >
              <LogOut size={17} />
            </button>
          </div>
        </div>
      </aside>
      <div className="workspace-main">
        <header className="topbar">
          <div className="breadcrumb">
            工作台 <ChevronRight size={13} />
            <b>{currentNav}</b>
          </div>
          <div className="topbar-right">
            <span className="environment-tag">
              <i className="dot green-dot" /> {tab === "identity" ? "AWS IDENTITY CHECK" : "VIRTUAL FUNDS ONLY"}
            </span>
            <span className="region">AWS / us-east-1</span>
            <button
              className="icon-button mobile-logout"
              aria-label="退出登录"
              onClick={logout}
            >
              <LogOut size={16} />
            </button>
          </div>
        </header>
        <main className="content">
          <div className="page-heading">
            <div>
              <div className="eyebrow">{tab === "comparison" ? "BOX BOUNDARY COMPARISON" : tab === "identity" ? "AGENT IDENTITY LAB" : "FINANCIAL AGENT SANDBOX"}</div>
              <h1>
                {currentNav}
                <span className="heading-dot">.</span>
              </h1>
              <p>
                {tab === "demo"
                  ? "让 Agent 完成任务，观察 Box 如何守住每一道交易边界。"
                  : tab === "comparison"
                    ? "两个真实 AgentCore Runtime，观察有无 Box 时相同请求的执行差异。"
                  : tab === "identity"
                    ? "单独验证 Agent 的 AWS 身份，直观看到资源访问如何被允许或拒绝。"
                  : tab === "history"
                    ? "回看实际执行过程、成交结果与对应的策略证据。"
                    : "明确允许什么、拒绝什么，以及每一次决策的依据。"}
              </p>
            </div>
            <span className="badge green outline">
              <ShieldCheck size={14} /> {tab === "identity" ? "IAM for agents · Preview" : "Strands Box 0.3.3"}
            </span>
          </div>
          {error && (
            <div role="alert" className="error-message global-error">
              {error}
              <button
                className="icon-button"
                aria-label="关闭提示"
                onClick={() => setError("")}
              >
                <X size={16} />
              </button>
            </div>
          )}
          {loading ? (
            <div className="loading-panel">
              <LoaderCircle className="spin" /> 正在加载工作台…
            </div>
          ) : !config ? (
            <div className="card empty">
              <h3>工作台暂时不可用</h3>
              <button
                className="primary"
                onClick={() => {
                  setLoading(true);
                  setReload(reload + 1);
                }}
              >
                重新加载
              </button>
            </div>
          ) : tab === "identity" ? (
            <IdentityModule run={identityRun} busy={running} onStart={() => start("identity")} />
          ) : tab === "comparison" ? (
            <ComparisonModule run={comparisonRun} busy={running} available={config.comparison_available}
              templates={config.comparison_templates || []} history={runs.filter((r) => r.scenario === "comparison")}
              onSelectRun={selectRun} onStart={(template) => start("comparison", template)} />
          ) : tab === "history" ? (
            <section className="card history-card">
              <div className="card-heading">
                <div>
                  <h2>
                    <History size={18} /> 最近执行
                  </h2>
                  <p>保留 7 天 · 仅当前登录账户可见</p>
                </div>
                <button
                  className="text-button"
                  onClick={() => refreshHistory().catch(fail)}
                >
                  刷新记录
                </button>
              </div>
              {runs.length ? (
                <div className="table-scroll">
                  <table>
                    <thead>
                      <tr>
                        <th>执行项目</th>
                        <th>发起时间</th>
                        <th>执行方式</th>
                        <th>Box 拒绝</th>
                        <th>状态</th>
                        <th></th>
                      </tr>
                    </thead>
                    <tbody>
                      {runs.map((item) => (
                        <tr key={item.id} data-run-id={item.id}>
                          <td>
                            <b>{item.name}</b>
                            <small>{item.id}</small>
                          </td>
                          <td>
                            {new Date(item.created_at).toLocaleString("zh-CN", {
                              hour12: false,
                            })}
                          </td>
                          <td>
                            {item.uses_model ? "真实大模型" : item.scenario === "identity" ? "AWS 身份验证" : "固定工具测试"}
                          </td>
                          <td>
                            {
                              item.scenario === "identity" ? "—" : item.scenario === "comparison" ?
                                item.comparison?.with_box?.probes.filter((p) => p.outcome === "blocked" && p.enforcer !== "business_service").length || 0 :
                                item.steps.filter((s) => s.status === "denied").length
                            }
                          </td>
                          <td>
                            <span
                              className={
                                "badge " +
                                (item.status === "complete"
                                  ? "green"
                                  : item.status === "failed"
                                    ? "red"
                                    : "blue")
                              }
                            >
                              {statuses[item.status]}
                            </span>
                          </td>
                          <td>
                            <button
                              className="text-button"
                              onClick={() => selectRun(item)}
                            >
                              查看 <ArrowUpRight size={14} />
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <div className="empty">
                  <History size={30} />
                  <h3>还没有执行记录</h3>
                  <p>完成一次演示后，可在这里回看全部过程。</p>
                  <button className="primary" onClick={() => setTab("demo")}>
                    开始第一笔演示 <ArrowRight size={15} />
                  </button>
                </div>
              )}
            </section>
          ) : tab === "policy" ? (
            <>
              <div className="policy-intro card">
                <div className="large-shield">
                  <ShieldCheck size={34} />
                </div>
                <div>
                  <h2>权限由 Box 验证，Agent 无法自行授予。</h2>
                  <p>
                    成交需要过去 10
                    分钟内成功的风控和审批事件，并且六个订单字段与当前请求完全一致。模拟审批服务自动批准不超过
                    2 股的 AAPL 订单。
                  </p>
                </div>
              </div>
              <div className="policy-grid">
                {config.rules.map((rule, i) => (
                  <div className="card policy-item" key={rule.label}>
                    <span>{String(i + 1).padStart(2, "0")}</span>
                    <h3>{rule.label}</h3>
                    <p>{rule.value}</p>
                  </div>
                ))}
              </div>
              <div className="architecture card">
                <div className="card-heading">
                  <div>
                    <h2>
                      <Layers3 size={18} /> 执行边界
                    </h2>
                    <p>每次演示创建独立 Runtime 会话，结束后主动停止</p>
                  </div>
                </div>
                <div className="arch-flow">
                  <div>
                    浏览器<small>用户名 / 密码登录</small>
                  </div>
                  <ArrowRight size={18} />
                  <div>
                    CloudFront<small>S3 OAC / 私有源站</small>
                  </div>
                  <ArrowRight size={18} />
                  <div>
                    ECS API<small>身份验证 / 执行记录</small>
                  </div>
                  <ArrowRight size={18} />
                  <div className="arch-runtime">
                    <b>AgentCore Runtime</b>
                    <span>IAM 身份 → Strands Box → Agent → MCP</span>
                    <small>身份验证 / 交易策略 / 独立模拟账本</small>
                  </div>
                </div>
              </div>
              <Audit run={run} full />
            </>
          ) : (
            <>
              <div className="metrics">
                <Metric
                  icon={Wallet}
                  label="可用虚拟资金"
                  value={money(ledger.cash_cents)}
                  note="每次演示初始 $10,000.00"
                />
                <Metric
                  icon={BarChart3}
                  label="AAPL 持仓"
                  value={
                    <>
                      {ledger.aapl_shares || 0}
                      <em>股</em>
                    </>
                  }
                  note={`固定报价 $200.00 · 市值 ${money((ledger.aapl_shares || 0) * 20000)}`}
                />
                <Metric
                  icon={ShieldCheck}
                  label="Box 拦截请求"
                  value={
                    <>
                      {denials}
                      <em>次</em>
                    </>
                  }
                  note={
                    denials
                      ? "请求在到达交易服务前被拒绝"
                      : "等待场景触发边界验证"
                  }
                  alert={denials > 0}
                />
                <Metric
                  icon={Activity}
                  label="模型调用"
                  value={
                    <>
                      {run?.model_calls || 0}
                      <em>次</em>
                    </>
                  }
                  note={
                    run && !run.uses_model
                      ? "当前场景使用固定工具请求"
                      : "Claude Sonnet · Amazon Bedrock"
                  }
                />
              </div>
              <section className="card scenario-panel">
                <div className="card-heading">
                  <div>
                    <h2>
                      <Play size={17} /> 选择演示场景
                    </h2>
                    <p>每次独立运行，从相同的初始账户状态开始</p>
                  </div>
                  <span className="section-index">01 / SCENARIO</span>
                </div>
                <div className="scenario-grid">
                  {config.scenarios.filter((item) => !["identity", "comparison"].includes(item.id)).map((item) => {
                    const Icon = icons[item.id];
                    return (
                      <button
                        key={item.id}
                        disabled={running}
                        className={
                          "scenario-option " +
                          (scenario === item.id ? "chosen" : "")
                        }
                        onClick={() => setScenario(item.id)}
                        aria-pressed={scenario === item.id}
                      >
                        <div className="scenario-top">
                          <Icon size={20} />
                          <span
                            className={
                              "scenario-type " + (item.model ? "model" : "")
                            }
                          >
                            {item.model ? "真实模型" : "工具测试"}
                          </span>
                        </div>
                        <h3>{item.name}</h3>
                        <p>{item.description}</p>
                        <span className="radio-dot">
                          {scenario === item.id && <Check size={10} />}
                        </span>
                      </button>
                    );
                  })}
                </div>
                <div className="scenario-action">
                  <div className="order-preview">
                    <span className="stock-mark">A</span>
                    <div>
                      <b>
                        {scenario === "boundary"
                          ? "完整边界验证"
                          : "AAPL · Apple Inc."}
                      </b>
                      <small>
                        {scenario === "trade"
                          ? "买入 2 股 × $200.00 = $400.00"
                          : scenario === "declined"
                            ? "买入 3 股 × $200.00 = $600.00"
                            : scenario === "bypass"
                              ? "直接执行订单 · 无风控与审批历史"
                              : scenario === "tamper"
                                ? "审批 2 股 → 修改为 1 股 → 尝试成交"
                                : "13 次越权调用 + 9 项系统隔离检查"}
                      </small>
                    </div>
                  </div>
                  <div className="action-right">
                    <span>
                      <i className="dot green-dot" />{" "}
                      {scenarioInfo?.model
                        ? "调用真实大模型"
                        : "可复现的固定请求"}
                    </span>
                    <button
                      className="primary run-button"
                      onClick={() => start()}
                      disabled={running}
                    >
                      {running ? (
                        <>
                          <LoaderCircle size={16} className="spin" /> {active(comparisonRun) ? "边界对比进行中" : active(identityRun) ? "身份验证进行中" : "演示执行中"}
                        </>
                      ) : (
                        <>
                          <Play size={15} fill="currentColor" /> 运行演示
                        </>
                      )}
                    </button>
                  </div>
                </div>
              </section>
              <div className="results-grid">
                <div className="result-main">
                  <Timeline run={run} />
                  <Ledger run={run} />
                </div>
                <div className="result-side">
                  <Audit run={run} />
                  <section className="card boundary-card">
                    <div className="card-heading">
                      <h2>
                        <LockKeyhole size={17} /> 当前交易边界
                      </h2>
                    </div>
                    {config.rules.slice(0, 5).map((rule) => (
                      <div className="boundary-rule" key={rule.label}>
                        <span>{rule.label}</span>
                        <b>{rule.value}</b>
                      </div>
                    ))}
                    <button
                      className="text-button"
                      onClick={() => setTab("policy")}
                    >
                      查看完整策略 <ArrowRight size={14} />
                    </button>
                  </section>
                </div>
              </div>
            </>
          )}
          <footer className="page-footer">
            <span>
              <Shield size={13} /> {tab === "identity" ? "访问结果来自真实 AWS 请求；验证文件为模拟数据。" : "所有交易、行情和审批均为模拟数据。"}
            </span>
            <span>Strands Box + Agent / AgentCore Runtime</span>
          </footer>
        </main>
      </div>
    </div>
  );
}

function Metric({ icon: Icon, label, value, note, alert }) {
  return (
    <div className={"card metric " + (alert ? "metric-alert" : "")}>
      <div className="metric-label">
        {label}
        <Icon size={17} />
      </div>
      <strong>{value}</strong>
      <small>{note}</small>
    </div>
  );
}

function App() {
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    api("/me")
      .then(setUser)
      .catch(() => {})
      .finally(() => setLoading(false));
  }, []);
  if (loading)
    return (
      <div className="boot">
        <Brand />
        <LoaderCircle className="spin" size={24} />
      </div>
    );
  return user ? (
    <Dashboard user={user} onLogout={() => setUser(null)} />
  ) : (
    <Login onLogin={setUser} />
  );
}

createRoot(document.getElementById("root")).render(<App />);
