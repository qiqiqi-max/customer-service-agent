import { BookOpen, ChevronRight, ClipboardCheck, RotateCcw } from "lucide-react";
import { useEffect, useState } from "react";
import { ticketsApi, type FaqPair, type StaffTicket, type TicketCandidate, type TicketReview } from "../api/tickets";
import "../styles/ticket-review.css";

const levels = { none: "未命中风险", low: "低风险", medium: "中风险", high: "高风险" };
const roles = { agent: "AI", staff: "人工", customer: "客户" };
const states = { pending_review: "待审核", published: "已发布", rejected: "已拒绝" };

export function TicketReviewPanel({ ticket }: { ticket: StaffTicket }) {
  const [review, setReview] = useState<TicketReview>();
  const [error, setError] = useState("");
  const [version, refresh] = useState(0);
  const [expanded, setExpanded] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    setError("");
    ticketsApi.review(ticket.id, controller.signal).then(result => {
      if (!controller.signal.aborted) setReview(result);
    }).catch(() => {
      if (!controller.signal.aborted) setError("暂时无法加载复盘记录。");
    });
    return () => controller.abort();
  }, [ticket.id, version]);

  const { quality, candidate } = review ?? {};
  const hasReply = quality && quality.counts.agent + quality.counts.staff > 0;
  const canExtract = hasReply && (!candidate || candidate.status === "rejected");
  return (
    <section className="review-panel" aria-label="工单复盘">
      <header>
        <h3><ClipboardCheck size={17} />结单质检</h3>
        <span>{ticket.rating ? `客户评价 ${ticket.rating} 分` : "客户未评价"}</span>
        <button type="button" className="icon-btn" aria-label="刷新复盘" disabled={submitting}
          onClick={() => refresh(v => v + 1)}><RotateCcw size={15} /></button>
      </header>
      {error ? <p role="alert">{error}</p> : !quality ? <p role="status">正在读取质检结果…</p> : <>
        {hasReply ? <div className="review-summary">
          <strong className={quality.hit_count ? "has-risk" : ""}>{levels[quality.risk_level]}</strong>
          <span>规则质检 · AI 回复 {quality.counts.agent} 条 · 人工回复 {quality.counts.staff} 条</span>
        </div> : <p>暂无客服回复，未进行风险判定。</p>}
        {quality.hit_count > 0 && <details className="review-risk" open>
          <summary>命中 {quality.hit_count} 处{quality.hit_count > quality.hits.length && "，展示风险最高的 20 处"}</summary>
          {quality.hits.map((hit, index) => {
            const loaded = ticket.messages.some(m => m.id === hit.message_id);
            return <button className="review-hit" type="button" key={index} disabled={!loaded}
              onClick={() => document.getElementById(`ticket-message-${hit.message_id}`)?.focus()}>
              {roles[hit.source]} #{hit.message_id} · {hit.category}「{hit.keyword}」
              {loaded ? <ChevronRight size={14} /> : "（请先加载更早消息）"}
            </button>;
          })}
          {quality.suggestions.map(tip => <p key={tip}>{tip}</p>)}
        </details>}
        {candidate && <p role="status">FAQ #{candidate.id} · {states[candidate.status]}
          {candidate.status === "pending_review" && "，审核员可在「售后待办」处理。"}
        </p>}
        {canExtract && <div className="review-faq">
          <button type="button" className="btn sm" aria-expanded={expanded} disabled={submitting}
            onClick={() => setExpanded(!expanded)}><BookOpen size={15} />{expanded ? "收起 FAQ" : "提取 FAQ"}</button>
          {expanded && <FaqEditor ticket={ticket} submitting={submitting} onBusy={setSubmitting}
            onSaved={value => { setReview({ quality, candidate: value }); setExpanded(false); }} />}
        </div>}
      </>}
    </section>
  );
}

function FaqEditor({ ticket, submitting, onBusy, onSaved }: {
  ticket: StaffTicket; submitting: boolean; onBusy: (busy: boolean) => void; onSaved: (candidate: TicketCandidate) => void;
}) {
  const replies = ticket.messages.filter(m => m.source !== "customer");
  const questions = ticket.messages.filter(m => m.source === "customer" && m.id < (replies.at(-1)?.id ?? 0));
  const [question, setQuestion] = useState(questions.at(-1)?.id);
  const [answer, setAnswer] = useState(replies.at(-1)?.id);
  const questionId = question ?? questions.at(-1)?.id;
  const answerId = answer ?? replies.at(-1)?.id;
  const [preview, setPreview] = useState<{ question: string; answer: string; pair: FaqPair }>();
  const [error, setError] = useState("");
  const [version, retry] = useState(0);

  useEffect(() => {
    if (!questionId || !answerId) return;
    const controller = new AbortController();
    const pair = { question_id: questionId, answer_id: answerId };
    setError("");
    ticketsApi.previewFaq(ticket.id, pair, controller.signal).then(result => {
      if (!controller.signal.aborted) setPreview({ ...result, pair });
    }).catch(() => {
      if (!controller.signal.aborted) setError("无法生成脱敏预览，请重试。");
    });
    return () => controller.abort();
  }, [ticket.id, questionId, answerId, version]);

  if (!questionId || !answerId) return <p>没有可配对的问答，请先加载更早消息。</p>;
  const current = preview?.pair.question_id === questionId && preview.pair.answer_id === answerId ? preview : null;

  async function submit() {
    if (!current || submitting) return;
    onBusy(true);
    setError("");
    try {
      onSaved(await ticketsApi.submitFaq(ticket.id, current.pair));
    } catch (e) {
      setError(e instanceof Error ? e.message : "送审失败，请重试。");
    } finally {
      onBusy(false);
    }
  }

  return <div className="review-editor">
    <label className="field">客户问题
      <select disabled={submitting} value={questionId} onChange={event => {
        const id = Number(event.target.value);
        setQuestion(id);
        setAnswer(replies.find(m => m.id > id)?.id);
      }}>
        {questions.map(m => <option key={m.id} value={m.id}>#{m.id} · {m.content.slice(0, 60)}</option>)}
      </select>
    </label>
    <label className="field">客服回复
      <select disabled={submitting} value={answerId} onChange={event => setAnswer(Number(event.target.value))}>
        {replies.filter(m => m.id > questionId).map(m =>
          <option key={m.id} value={m.id}>{roles[m.source]} #{m.id} · {m.content.slice(0, 60)}</option>)}
      </select>
    </label>
    {current && <div className="review-preview">
      <strong>脱敏预览</strong>
      <p>问：{current.question}</p><p>答：{current.answer}</p>
      <small>请核对个人信息及业务细节。审核通过后才会进入知识库。</small>
    </div>}
    {error && <p role="alert">{error}</p>}
    {error && !current ? <button type="button" className="btn sm" onClick={() => retry(v => v + 1)}>重新预览</button>
      : <button type="button" className="btn sm primary" disabled={submitting || !current} onClick={submit}>
        {submitting ? "正在送审…" : "提交 FAQ 审核"}
      </button>}
  </div>;
}
