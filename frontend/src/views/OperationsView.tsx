import { useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
import { request } from "../api/client";

type Stage = { name: string; duration_ms: number; hits?: number; ok?: boolean; used?: boolean };
type Run = {
  id: number; conversation_id: string; created_at: number; provider: string; model: string;
  duration_ms: number; first_token_ms: number | null; status: string; stages: Stage[];
  input_tokens: number | null; output_tokens: number | null; cost_cny: number | null;
};
type Report = {
  trend: { date: string; count: number }[];
  tickets: { total: number; closed: number; handoffs: number; waiting: number; ratings: number; average: number | null };
  metrics: { runs: number; success: number; streamed: number; p95_ms: number | null; first_token_p95_ms: number | null;
    tokens: number | null; priced: number; metered: number; cost_cny: number | null };
  reply_queue?: { active: number; oldest_ready_seconds: number | null; failed_last_hour: number;
    alerts: string[]; thresholds: { oldest_ready_seconds: number; failed_last_hour: number } };
  recent: Run[];
};

const labels: Record<string, string> = {
  mock: "模拟回复", retrieval: "知识检索", memory: "会话记忆", model: "模型调用",
  order_check: "订单查询", pack_track: "物流查询", order_refund: "退款申请", tool: "业务工具"
};
const states: Record<string, string> = { ok: "成功", error: "失败", interrupted: "中断", empty: "空回复" };
const percent = (a: number, b: number) => b ? (a * 100 / b).toFixed(1) + "%" : "—";
const money = (v: number | null) => v == null ? "未计价" : "¥" + Number(v).toLocaleString("zh-CN", { maximumFractionDigits: 8 });
const ms = (v: number | null) => v == null ? "—" : v + " ms";

function Trace({ run }: { run: Run }) {
  return <details className="run-row">
    <summary>
      <span className={run.status === "ok" ? "run-ok" : "run-fail"}>{states[run.status] ?? run.status}</span>
      <span>{run.model || run.provider}</span><b>{ms(run.duration_ms)}</b>
      <time>{new Date(run.created_at * 1000).toLocaleString("zh-CN")}</time>
    </summary>
    <div className="run-meta">
      <span>会话 {run.conversation_id}</span>
      <span>首字 {ms(run.first_token_ms)}</span>
      <span>输入 {run.input_tokens ?? "—"} · 输出 {run.output_tokens ?? "—"} Token</span>
      <span>{money(run.cost_cny)}</span>
    </div>
    <ol>{run.stages.map((stage, index) => <li key={index}>
      <span>{labels[stage.name] ?? stage.name}{stage.ok === false ? " · 异常" : ""}
        {stage.hits !== undefined && ` · ${stage.hits} 条`}{stage.used ? " · 已使用" : ""}</span>
      <i aria-hidden="true"><b style={{ width: Math.min(100, stage.duration_ms / Math.max(1, run.duration_ms) * 100) + "%" }} /></i>
      <span>{ms(stage.duration_ms)}</span>
    </li>)}</ol>
  </details>;
}

function Overview({ report }: { report: Report }) {
  const { tickets: t, metrics: m, trend, recent, reply_queue: queue } = report;
  const max = Math.max(1, ...trend.map(d => d.count));
  const cards = [
    ["新会话", trend.reduce((sum, d) => sum + d.count, 0), `其中工单 ${t.total} 单`],
    ["工单结单率", percent(t.closed, t.total), `已结单 ${t.closed} 单`],
    ["转人工率", percent(t.handoffs, t.total), `当前待接管 ${t.waiting} 单`],
    ["客户评分", t.average == null ? "—" : Number(t.average).toFixed(1) + " / 5", `${t.ratings} 份评价`]
  ];
  return <>
    <div className="ops-cards">{cards.map(([name, value, hint]) =>
      <div className="panel" key={name}><span>{name}</span><strong>{value}</strong><small>{hint}</small></div>
    )}</div>
    {queue && <section className="panel">
      <div className="panel-head"><h2>回复队列</h2><small>近 1 小时失败 {queue.failed_last_hour} 次</small></div>
      <dl className="ops-metrics">
        <dt>正在处理或等待</dt><dd>{queue.active}</dd>
        <dt>最久待调度</dt><dd>{queue.oldest_ready_seconds == null ? "无" : `${queue.oldest_ready_seconds} 秒`}</dd>
      </dl>
      {queue.alerts.length > 0 && <ul className="ops-alerts" aria-label="回复队列提醒">
        {queue.alerts.includes("reply_queue_wait") && <li>待调度回复已等待至少 {queue.thresholds.oldest_ready_seconds} 秒，请检查回复服务。</li>}
        {queue.alerts.includes("reply_failures") && <li>近 1 小时自动回复失败达到 {queue.thresholds.failed_last_hour} 次，请优先查看客服待办。</li>}
      </ul>}
    </section>}
    <div className="ops-panels">
      <section className="panel">
        <div className="panel-head"><h2>每日新会话</h2><small>按北京时间统计</small></div>
        <div className="ops-chart" role="region" tabIndex={0} aria-label="每日新会话数量">
          {trend.map(d => <div key={d.date} title={d.date + " · " + d.count + " 次"}>
            <b>{d.count}</b><i aria-hidden="true" style={{ height: Math.max(2, d.count / max * 113) }} /><small>{d.date.slice(5)}</small>
          </div>)}
        </div>
      </section>
      <section className="panel">
        <div className="panel-head"><h2>Agent 表现</h2><small>{m.runs} 次调用</small></div>
        <dl className="ops-metrics">
          <dt>回复成功率</dt><dd>{percent(m.success, m.runs)}</dd>
          <dt>总耗时 P95</dt><dd>{ms(m.p95_ms)}</dd>
          <dt>流式首字 P95</dt><dd>{ms(m.first_token_p95_ms)}</dd>
          <dt>Token 用量 · {m.metered} 次有记录</dt><dd>{m.tokens?.toLocaleString() ?? "—"}</dd>
          <dt>预估费用 · {m.priced} 次已计价</dt><dd>{money(m.cost_cny)}</dd>
        </dl>
      </section>
    </div>
    <section className="panel">
      <div className="panel-head"><h2>调用链</h2><small>最近 {recent.length} 次 · 点击展开</small></div>
      {recent.length ? recent.map(run => <Trace run={run} key={run.id} />)
        : <p className="ticket-empty">此时间段内暂无调用记录。</p>}
    </section>
  </>;
}

export function OperationsView({ accountId }: { accountId: string }) {
  const [days, setDays] = useState(7);
  const [version, setVersion] = useState(0);
  const [data, setData] = useState<Report>();
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    setData(undefined);
    setError("");
    if (!accountId.trim()) return;
    const query = new URLSearchParams({ account_id: accountId, days: String(days) });
    const timer = window.setTimeout(() => {
      request<Report>("/api/operations?" + query, { signal: controller.signal })
        .then(value => { if (!controller.signal.aborted) setData(value); })
        .catch(e => { if (!controller.signal.aborted) setError(e.message); });
    }, 180);
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [accountId, days, version]);
  return <div className="page operations">
    <div className="ops-controls">
      {[1, 7, 30].map(n => <button type="button" key={n} className={days === n ? "btn is-active" : "btn"}
        onClick={() => setDays(n)} aria-pressed={days === n}>{n === 1 ? "今天" : `近 ${n} 天`}</button>)}
      <button type="button" className="btn" onClick={() => setVersion(v => v + 1)}><RefreshCw size={14} /> 刷新</button>
    </div>
    {error ? <p role="alert" className="ticket-error">{error}</p> : data ? <Overview report={data} />
      : <p>{accountId.trim() ? "正在读取运营数据…" : "请输入客户账号。"}</p>}
  </div>;
}
