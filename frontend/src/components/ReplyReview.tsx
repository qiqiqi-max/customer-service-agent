import { BookOpen, ChevronDown, ChevronLeft, ChevronRight, FlaskConical, RefreshCw, ScanSearch } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { ApiError } from "../api/client";
import {
  replyApi, type ReviewChange, type ReviewItem, type ReviewPage, type Reason
} from "../api/replyReview";
import { SampleExport } from "./SampleExport";
import "../styles/reply-review.css";

type Props = {
  ticketId: string;
  busy: boolean;
  pending: number;
  onChanged: () => void;
  onAdopt?: (text: string) => void;
};

const reasons = { knowledge: "知识内容有误", business: "业务信息有误", wording: "表达不当", other: "其他问题" };
const states = { result: "有返回记录", empty: "无结果", failed: "调用失败", unknown: "结果未知" };
const verdicts = { useful: "有帮助", needs_fix: "待纠正", resolved: "已处理" };
const retrieval = { hit: "检索到资料", empty: "未检索到匹配资料", clarify: "需要澄清问题", unknown: "暂无知识检索记录" };

function Evidence({ evidence }: Pick<ReviewItem, "evidence">) {
  return <section className="reply-evidence" aria-label="回复依据">
    <h4><BookOpen size={15} />回复依据</h4>
    {evidence.tools.map((tool, i) => <div key={i} className="reply-tool">
      <span>{tool.name}</span><small>{states[tool.state]}</small>
    </div>)}
    {evidence.sources.length ? <>
      {evidence.sources.map((source, i) => <details key={i} open={i === 0}>
        <summary><b>{source.kind === "faq" ? "FAQ" : "Dify"}</b> {source.title}</summary>
        <p>{source.excerpt}</p>
      </details>)}
      <small>以上是当时检索到的片段，无法确认 AI 是否采用。</small>
    </> : <small>{retrieval[evidence.retrieval]}</small>}
  </section>;
}

export function ReplyReview({ ticketId, pending, busy, onChanged, onAdopt }: Props) {
  const [open, setOpen] = useState(false);
  const [onlyOpen, setOnlyOpen] = useState(false);
  const [version, setVersion] = useState(0);
  const [page, setPage] = useState<ReviewPage>();
  const [index, setIndex] = useState(0);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [conflict, setConflict] = useState(false);
  const [editing, setEditing] = useState(false);
  const [comment, setComment] = useState("");
  const [reason, setReason] = useState<Reason>("knowledge");
  const [sampleOpen, setSampleOpen] = useState(false);
  const controller = useRef<AbortController | null>(null);
  const item = page?.items[index];
  const feedback = item?.feedback;
  const locked = busy || saving || loading;

  useEffect(() => {
    if (!open) return;
    const request = new AbortController();
    controller.current = request;
    setLoading(true);
    setError("");
    setPage(undefined);
    setIndex(0);
    setEditing(false);
    setConflict(false);
    replyApi.page(ticketId, undefined, onlyOpen, request.signal).then(result => {
      if (!request.signal.aborted) setPage(result);
    }).catch(() => {
      if (!request.signal.aborted) setError("复核记录加载失败，请重试。");
    }).finally(() => {
      if (!request.signal.aborted) setLoading(false);
    });
    return () => controller.current?.abort();
  }, [ticketId, open, onlyOpen, version]);

  useEffect(() => {
    setSampleOpen(false);
  }, [ticketId, open, index, item?.message_id, version]);

  async function move(step: number) {
    if (!page || !item || locked) return;
    setError("");
    const next = index + step;
    if (next === page.items.length && page.has_more) {
      const request = new AbortController();
      controller.current = request;
      setLoading(true);
      try {
        const batch = await replyApi.page(ticketId, item.message_id, onlyOpen, request.signal);
        if (request.signal.aborted) return;
        setPage({ ...batch, items: [...page.items, ...batch.items] });
        if (!batch.items.length) return;
      } catch {
        if (!request.signal.aborted) setError("加载较早回复失败，请重试。");
        return;
      } finally {
        if (!request.signal.aborted) setLoading(false);
      }
    }
    setIndex(next);
  }

  async function save(change: ReviewChange) {
    if (locked || !item || !page?.can_review || conflict) return;
    const request = new AbortController();
    controller.current = request;
    setSaving(true);
    setError("");
    try {
      const updated = await replyApi.save(ticketId, item.message_id, feedback?.revision ?? 0, change, request.signal);
      if (request.signal.aborted) return;
      setEditing(false);
      if (onlyOpen && updated.verdict === "resolved") setVersion(v => v + 1);
      else setPage({ ...page, items: page.items.map(row => row.message_id === item.message_id
        ? { ...row, feedback: updated } : row) });
      onChanged();
    } catch (e) {
      if (request.signal.aborted) return;
      setConflict(e instanceof ApiError && e.status === 409);
      setError(e instanceof Error ? e.message : "复核未保存，请重试。");
    } finally {
      if (!request.signal.aborted) setSaving(false);
    }
  }

  function reload() {
    if (!editing || !comment.trim() || window.confirm("刷新会清除未保存的修正建议，确认刷新？")) {
      setVersion(v => v + 1);
    }
  }

  return <section className="reply-review" aria-label="AI 回复复核">
    <button type="button" className="reply-toggle" aria-expanded={open} disabled={saving}
      onClick={() => setOpen(!open)}>
      <ScanSearch size={17} />AI 回复复核
      {pending > 0 && <span className="review-count">{pending} 条待纠正</span>}
      <ChevronDown size={16} />
    </button>
    {open && <div className="reply-body">
      <div className="reply-controls">
        <label><input type="checkbox" checked={onlyOpen} disabled={locked || editing}
          onChange={event => setOnlyOpen(event.target.checked)} />仅看待纠正</label>
        <button type="button" className="icon-btn" aria-label="刷新复核" disabled={locked}
          onClick={reload}><RefreshCw size={15} /></button>
        {page && (page.has_more || page.items.length > 1) && <>
          <button type="button" className="icon-btn" disabled={locked || editing || index === 0}
            aria-label="较新一条" onClick={() => void move(-1)}><ChevronLeft size={17} /></button>
          <small>第 {index + 1} 条</small>
          <button type="button" className="icon-btn" aria-label="较早一条" onClick={() => void move(1)}
            disabled={locked || editing || (!page.has_more && index === page.items.length - 1)}>
            <ChevronRight size={17} /></button>
        </>}
      </div>
      {loading && <small role="status">正在读取复核记录…</small>}
      {error && <div role="alert" className="ticket-error">{error}
        {(!page || conflict) && <button className="btn sm" type="button" onClick={reload}>重新加载</button>}
      </div>}
      {page && !item && <p>{onlyOpen ? "没有待纠正的回复。" : "此工单暂无 AI 回复。"}</p>}
      {page && item && <div className="reply-item" key={item.message_id}>
        <div className="reply-pair">
          <small>客户提问</small><p>{item.question || "未找到对应的客户消息"}</p>
          <small>AI 原回复 · {new Date(item.created_at * 1000).toLocaleString("zh-CN")}</small>
          <p>{item.answer}</p>
        </div>
        <Evidence evidence={item.evidence} />
        {feedback && <div className="reply-feedback" data-state={feedback.verdict} role="status">
          <strong>{verdicts[feedback.verdict]}{feedback.reason && " · " + reasons[feedback.reason]}</strong>
          {feedback.comment && <p>{feedback.comment}</p>}
          <small>最近更新 · {feedback.author_id} · {new Date(feedback.updated_at * 1000).toLocaleString("zh-CN")}</small>
        </div>}
        {page.can_export && feedback?.verdict === "resolved" && !sampleOpen && <div className="reply-controls">
          <button type="button" className="btn sm" disabled={locked || conflict}
            onClick={() => setSampleOpen(true)}>
            <FlaskConical size={14} />生成评测样本
          </button>
        </div>}
        {sampleOpen && feedback?.verdict === "resolved" && <SampleExport
          key={`${item.message_id}:${feedback.revision}`}
          ticketId={ticketId}
          messageId={item.message_id}
          revision={feedback.revision}
          locked={locked}
          onClose={() => setSampleOpen(false)}
          onReloadReview={reload}
        />}
        {!page.can_review ? <small>当前为只读，负责人、结单人或审核员可提交复核。</small>
        : editing ? <form onSubmit={event => {
          event.preventDefault();
          if (comment.trim()) void save({ verdict: "needs_fix", reason, comment: comment.trim() });
        }}>
          <label className="field">问题类型
            <select value={reason} disabled={locked} onChange={event => setReason(event.target.value as Reason)}>
              {Object.entries(reasons).map(([key, title]) => <option key={key} value={key}>{title}</option>)}
            </select>
          </label>
          <label className="field">修正建议
            <textarea required maxLength={500} rows={3} disabled={locked} value={comment}
              placeholder="写下核实后的回复，保存后仅员工可见" onChange={event => setComment(event.target.value)} />
          </label>
          <div className="reply-controls">
            <button type="button" className="btn sm" disabled={locked} onClick={() => setEditing(false)}>取消</button>
            <button className="btn sm primary" disabled={locked || !comment.trim() || conflict}>保存纠正</button>
          </div>
        </form> : <div className="reply-controls">
          {!feedback && <button type="button" className="btn sm" disabled={locked || conflict}
            onClick={() => void save({ verdict: "useful" })}>有帮助</button>}
          <button type="button" className="btn sm" disabled={locked || conflict} onClick={() => {
            setComment(feedback?.comment ?? "");
            setReason(feedback?.reason ?? "knowledge");
            setEditing(true);
          }}>{feedback?.verdict === "needs_fix" ? "修改建议" : "需要纠正"}</button>
          {feedback?.verdict === "needs_fix" && <>
            {onAdopt && <button type="button" className="btn sm" disabled={locked || conflict}
              onClick={() => onAdopt(feedback.comment)}>填入回复</button>}
            <button type="button" className="btn primary sm" disabled={locked || conflict}
              onClick={() => void save({ verdict: "resolved" })}>标记已处理</button>
          </>}
        </div>}
      </div>}
    </div>}
  </section>;
}
