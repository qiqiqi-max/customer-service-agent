import { Activity, ChevronDown, RefreshCw } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { ticketsApi, type TicketRun } from "../api/tickets";
import {
  money, ms, runDateTime, runSendHints, runStatusLabels, runStatusTone, runTime, tokens
} from "../lib/runTrace";
import { TraceStages } from "./TraceStages";
import "../styles/ticket-runs.css";

type TicketRunsProps = {
  ticketId: string;
  questionIds: number[];
  onJumpQuestion: (id: number) => void;
};

export function TicketRuns({ ticketId, questionIds, onJumpQuestion }: TicketRunsProps) {
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<TicketRun[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(false);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [error, setError] = useState("");
  const [olderError, setOlderError] = useState(false);
  const [version, setVersion] = useState(0);
  const controller = useRef<AbortController | null>(null);

  useEffect(() => {
    if (!open) return;
    const request = new AbortController();
    controller.current?.abort();
    controller.current = request;
    setLoading(true);
    setLoadingOlder(false);
    setError("");
    setOlderError(false);
    setItems([]);
    setHasMore(false);
    ticketsApi.runs(ticketId, { limit: 10 }, request.signal).then(page => {
      if (request.signal.aborted) return;
      setItems(page.items);
      setHasMore(page.has_more);
    }).catch(() => {
      if (!request.signal.aborted) setError("执行轨迹加载失败，请重试。");
    }).finally(() => {
      if (!request.signal.aborted) setLoading(false);
    });
    return () => request.abort();
  }, [ticketId, open, version]);

  useEffect(() => () => controller.current?.abort(), []);

  useEffect(() => {
    if (open) return;
    controller.current?.abort();
    controller.current = null;
    setLoading(false);
    setLoadingOlder(false);
  }, [open]);

  async function loadOlder() {
    if (!items.length || !hasMore || loading || loadingOlder) return;
    const oldest = items[items.length - 1].id;
    controller.current?.abort();
    const request = new AbortController();
    controller.current = request;
    setLoadingOlder(true);
    setError("");
    setOlderError(false);
    try {
      const page = await ticketsApi.runs(ticketId, { limit: 10, before_id: oldest }, request.signal);
      if (request.signal.aborted) return;
      setItems(current => {
        const known = new Set(current.map(item => item.id));
        return [...current, ...page.items.filter(item => !known.has(item.id))];
      });
      setHasMore(page.has_more);
    } catch {
      if (!request.signal.aborted) {
        setError("更早的执行轨迹加载失败。");
        setOlderError(true);
      }
    } finally {
      if (!request.signal.aborted) setLoadingOlder(false);
    }
  }

  const busy = loading || loadingOlder;
  return <section className="ticket-runs" aria-label="AI 执行轨迹" aria-busy={busy}>
    <button type="button" className="runs-toggle" aria-expanded={open} onClick={() => setOpen(!open)}>
      <Activity size={17} />AI 执行轨迹
      {open && !!items.length && <span className="runs-count">{items.length} 条</span>}
      <ChevronDown size={16} />
    </button>
    {open && <div className="runs-body">
      <div className="runs-controls">
        <small>仅展示执行指标，不代表消息已发送。</small>
        <button type="button" className="icon-btn" aria-label="刷新执行轨迹" title="刷新执行轨迹"
          disabled={loading} onClick={() => setVersion(value => value + 1)}><RefreshCw size={15} /></button>
      </div>
      {loading && <small role="status">正在读取执行轨迹…</small>}
      {error && <div className="ticket-error runs-error" role="alert">
        <span>{error}</span>
        <button type="button" className="btn sm" disabled={busy}
          onClick={olderError ? () => void loadOlder() : () => setVersion(value => value + 1)}>
          {olderError ? "重试加载更早记录" : "重试"}
        </button>
      </div>}
      {!loading && !error && !items.length && <p className="ticket-empty">此工单暂无 AI 执行记录。</p>}
      {!!items.length && <div className="runs-list">
        {items.map(run => <RunRow key={run.id} run={run} questionIds={questionIds}
          onJumpQuestion={onJumpQuestion} />)}
      </div>}
      {hasMore && <button type="button" className="btn sm runs-more" disabled={busy}
        onClick={() => void loadOlder()}>{loadingOlder ? "正在加载更早记录…" : "加载更早记录"}</button>}
    </div>}
  </section>;
}

function RunRow({ run, questionIds, onJumpQuestion }: {
  run: TicketRun;
  questionIds: number[];
  onJumpQuestion: (id: number) => void;
}) {
  const mock = run.stages.some(stage => stage.name === "mock");
  const modeled = run.stages.some(stage => stage.name === "model");
  const questionId = run.question_id;
  const loaded = questionId != null && questionIds.includes(questionId);
  const kind = mock ? "模拟模式" : modeled ? "模型执行" : "执行记录";
  return <details className="run-row runs-row" data-status={run.status}>
    <summary>
      <span className={runStatusTone(run.status)}>{runStatusLabels[run.status] ?? "结果未知"}</span>
      <span className="runs-kind">{kind}{run.attempt != null && " · 第 " + run.attempt + " 次"}</span>
      <b>{ms(run.duration_ms)}</b>
      <time dateTime={runDateTime(run.created_at)}>{runTime(run.created_at)}</time>
    </summary>
    <div className="runs-run-body">
      <p className="runs-hint">{mock && "模拟模式未调用真实模型。"}{runSendHints[run.status] ?? runSendHints.unknown}</p>
      <div className="run-meta">
        <span>首字 {ms(run.first_token_ms)}</span>
        <span>输入 {tokens(run.input_tokens)} · 输出 {tokens(run.output_tokens)} Token</span>
        <span>{money(run.cost_cny)}</span>
        {questionId != null && (loaded
          ? <button type="button" className="btn sm" onClick={() => onJumpQuestion(questionId)}>查看提问</button>
          : <span className="runs-lost">对应提问未加载</span>)}
      </div>
      {run.stages.length
        ? <TraceStages stages={run.stages} total={run.duration_ms} />
        : <small className="runs-hint">未记录执行阶段。</small>}
    </div>
  </details>;
}
