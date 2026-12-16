import { RotateCcw, Search, Send } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { ticketsApi } from "../api/tickets";
import type { Assistance, QueueView, StaffTicket } from "../api/tickets";
import { TicketActions } from "../components/TicketActions";
import { ReplyReview } from "../components/ReplyReview";
import { TicketAssistant } from "../components/TicketAssistant";
import { TicketRuns } from "../components/TicketRuns";
import { OrderLinkForm } from "../components/OrderLinkForm";
import { TicketReviewPanel } from "../components/TicketReviewPanel";
import { RefundAudit, RefundProgress } from "../components/RefundProgress";
import { TicketList, TicketStatusLabel, TicketThread } from "../components/TicketThread";
import { useTicketFeed } from "../lib/useTicketFeed";
import "../styles/ticket-work.css";

type Draft = { reply?: string; refund?: string; note?: string };

export function SupportQueueView() {
  const [status, setStatus] = useState<"active" | "closed">("active");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [page, setPage] = useState(0);
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [view, setView] = useState<QueueView>("all");
  const [search, setSearch] = useState("");
  const [q, setQ] = useState("");
  const [suggestions] = useState(() => new Map<string, Assistance>());
  const composer = useRef<HTMLTextAreaElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [highlightId, setHighlightId] = useState<number | null>(null);
  const feed = useTicketFeed(null, status, selectedId, page, busy, view, q);
  const ticket = feed.ticket;
  const draftKey = (id: string) => JSON.stringify([feed.list?.staff_id, id]);
  const key = draftKey(selectedId ?? "");
  const { reply: draft = "", refund: refundReason = "", note = "" } = drafts[key] ?? {};

  useEffect(() => {
    if (highlightId === null) return;
    const timer = window.setTimeout(() => setHighlightId(null), 2000);
    return () => window.clearTimeout(timer);
  }, [highlightId]);

  function jumpToQuestion(id: number) {
    const target = document.getElementById(`ticket-message-${id}`);
    if (!target) return;
    setHighlightId(id);
    target.scrollIntoView({ block: "center", behavior: "smooth" });
    target.focus({ preventScroll: true });
  }

  function edit(change: Draft) {
    setDrafts(old => ({ ...old, [key]: { ...old[key], ...change } }));
  }

  useEffect(() => {
    if (busy || search.trim() === q) return;
    const timer = window.setTimeout(() => {
      setQ(search.trim());
      setPage(0);
      setSelectedId(null);
      setError("");
    }, 250);
    return () => window.clearTimeout(timer);
  }, [search, q, busy]);
  const canClaim = ticket?.status === "open" || ticket?.status === "waiting";
  const ownsTicket = ticket?.status === "assigned" && !!ticket.assignee_id && ticket.assignee_id === feed.list?.staff_id;
  const assistantKey = JSON.stringify([ticket?.assignee_id, ticket?.id, ticket?.assigned_at,
    ticket?.messages.at(-1)?.id, ticket?.order_id, ticket?.refund?.status]);
  const canRequestRefund = ownsTicket && !!ticket.order_id && !ticket.refund
    && ticket.refund_supported === true;
  const questionIds = ticket?.messages.filter(message => message.source === "customer")
    .map(message => message.id) ?? [];

  function select(id: string | null) {
    setSelectedId(id);
    setError("");
    setHighlightId(null);
  }

  function filter(next: "active" | "closed") {
    setStatus(next);
    if (next === "closed" && view === "waiting") setView("all");
    setPage(0);
    select(null);
  }

  async function mutate(action: () => Promise<StaffTicket>, clearDraft = false) {
    if (busy) return false;
    setBusy(true);
    setError("");
    try {
      const updated = await action();
      feed.update(updated);
      if (updated.status === "closed" || updated.assignee_id !== feed.list?.staff_id) {
        setDrafts(old => {
          const copy = { ...old };
          delete copy[key];
          return copy;
        });
      } else if (clearDraft) edit({ reply: "" });
      return true;
    } catch (error) {
      setError(error instanceof Error ? error.message : "工单操作失败。");
      return false;
    } finally {
      setBusy(false);
    }
  }

  function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (ticket && draft.trim() && ownsTicket) {
      void mutate(() => ticketsApi.reply(ticket.id, draft.trim()), true);
    }
  }

  function requestRefund(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!ticket || !canRequestRefund || !refundReason.trim()) return;
    void mutate(async () => {
      const { refund } = await ticketsApi.requestRefund(ticket.id, refundReason.trim());
      edit({ refund: "" });
      return { ...ticket, refund };
    });
  }

  return (
    <div className="page ticket-workspace">
      <aside className="panel ticket-sidebar" aria-label="工单队列">
        <div className="panel-head">
          <h2>工单队列</h2>
          <button type="button" className="icon-btn" title="刷新工单" onClick={feed.refresh} disabled={busy}>
            <RotateCcw size={15} />
          </button>
        </div>
        <div className="ticket-filters">
          <button className={`btn sm ${status === "active" ? "is-active" : ""}`} type="button"
            aria-pressed={status === "active"} disabled={busy} onClick={() => filter("active")}>待处理</button>
          <button className={`btn sm ${status === "closed" ? "is-active" : ""}`} type="button"
            aria-pressed={status === "closed"} disabled={busy} onClick={() => filter("closed")}>已结单</button>
        </div>
        <div className="queue-search">
          <label>
            <Search size={16} aria-hidden="true" />
            <input type="search" aria-label="搜索工单" placeholder="订单、客户、工单号或标题"
              value={search} disabled={busy} maxLength={100} onChange={event => setSearch(event.target.value)} />
          </label>
          <select aria-label="筛选工单" value={view} disabled={busy} onChange={event => {
            setView(event.target.value as QueueView);
            setPage(0);
            select(null);
          }}>
            <option value="all">全部工单</option>
            <option value="mine">我的工单</option>
            {status === "active" && <option value="waiting">待认领</option>}
            <option value="unread">有未读</option>
            <option value="urgent">已加急</option>
            <option value="needs_fix">AI 待纠正</option>
          </select>
        </div>
        {feed.error && <p className="ticket-error ticket-inset" role="alert">{feed.error}</p>}
        <fieldset className="ticket-fieldset" disabled={busy}>
          <TicketList tickets={feed.list?.tickets ?? []} selectedId={selectedId} onSelect={select} page={page}
            onPage={next => { setPage(next); select(null); }} staff
            hasDraft={id => Object.values(drafts[draftKey(id)] ?? {}).some(value => value.trim())} />
        </fieldset>
      </aside>
      <section className={`panel ticket-detail${ownsTicket ? " with-assistant" : ""}`} aria-label="工单详情">
        <div className="panel-head">
          <h2>{ticket?.title ?? "工单详情"}</h2>
          {ticket && <TicketStatusLabel status={ticket.status} />}
        </div>
        {ticket ? (
          <>
            <dl className="ticket-facts">
              <div><dt>客户</dt><dd>{ticket.account_id}</dd></div>
              {ticket.order_id && <div><dt>订单</dt><dd>{ticket.order_id}</dd></div>}
              {ticket.assignee_id && <div><dt>负责人</dt><dd>{ticket.assignee_id}</dd></div>}
              {ticket.closed_by && <div><dt>结单人</dt><dd>{ticket.closed_by}</dd></div>}
            </dl>
            <TicketActions key={ticket.id} ticket={ticket} owned={ownsTicket} busy={busy} note={note}
              setNote={value => edit({ note: value })} mutate={mutate} />
            <TicketThread ticket={ticket} older={feed.older} highlightId={highlightId} />
            <ReplyReview key={JSON.stringify([ticket.id, ticket.status, ticket.assignee_id])}
              ticketId={ticket.id} busy={busy} onChanged={feed.refresh}
              pending={feed.list?.tickets.find(row => row.id === ticket.id)?.review_pending ?? 0}
              onAdopt={ownsTicket ? text => {
                if (draft.trim() && draft !== text && !window.confirm("用修正建议替换已有的人工回复草稿？")) return;
                edit({ reply: text });
                composer.current?.focus();
              } : undefined} />
            <TicketRuns key={ticket.id} ticketId={ticket.id} questionIds={questionIds}
              onJumpQuestion={jumpToQuestion} />
            {error && <p className="ticket-error ticket-inset" role="alert">{error}</p>}
            {ownsTicket && !ticket.order_id && !ticket.refund && (
              <OrderLinkForm key={ticket.id} busy={busy}
                onLink={async id => { await mutate(() => ticketsApi.linkOrder(ticket.id, id)); }} />
            )}
            {ticket.status === "closed" && <TicketReviewPanel key={ticket.id} ticket={ticket} />}
            {ticket.refund && (
              <RefundProgress refund={ticket.refund}>
                <RefundAudit refund={ticket.refund} />
              </RefundProgress>
            )}
            {canRequestRefund && (
              <form className="ticket-composer" onSubmit={requestRefund}>
                <label className="field">
                  <span>退款原因</span>
                  <textarea rows={2} required maxLength={500} value={refundReason} disabled={busy}
                    onChange={event => edit({ refund: event.target.value })} />
                </label>
                <div className="ticket-actions">
                  <button className="btn" type="submit" disabled={busy || !refundReason.trim()}>提交退款申请</button>
                </div>
              </form>
            )}
            {canClaim && (
              <div className="ticket-actions ticket-inset">
                <button className="btn primary" type="button" disabled={busy}
                  onClick={() => void mutate(() => ticketsApi.claim(ticket.id))}>认领并接管</button>
              </div>
            )}
            {ownsTicket && (
              <TicketAssistant key={assistantKey} cacheKey={assistantKey} cache={suggestions} ticket={ticket}
                draft={draft} busy={busy} onAdopt={text => {
                  edit({ reply: text });
                  composer.current?.focus();
                }} />
            )}
            {ownsTicket && (
              <form className="ticket-composer" onSubmit={send}>
                <label className="field">
                  <span>人工回复</span>
                  <textarea ref={composer} rows={3} maxLength={4000} required value={draft} disabled={busy}
                    onChange={event => edit({ reply: event.target.value })} />
                </label>
                <div className="ticket-actions">
                  <button className="btn" type="button" disabled={busy}
                    onClick={() => void mutate(() => ticketsApi.close(ticket.id))}>结单</button>
                  <button className="btn primary" disabled={busy || !draft.trim()} type="submit">
                    <Send size={15} />发送回复
                  </button>
                </div>
              </form>
            )}
          </>
        ) : <p className="ticket-empty">{selectedId && !feed.error ? "正在加载工单。" : "选择工单以查看对话。"}</p>}
      </section>
    </div>
  );
}
