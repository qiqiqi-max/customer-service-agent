import { RotateCcw, Send } from "lucide-react";
import { useRef, useState } from "react";
import type { FormEvent } from "react";
import { ticketsApi } from "../api/tickets";
import type { Assistance, StaffTicket } from "../api/tickets";
import { TicketAssistant } from "../components/TicketAssistant";
import { OrderLinkForm } from "../components/OrderLinkForm";
import { TicketReviewPanel } from "../components/TicketReviewPanel";
import { RefundAudit, RefundProgress } from "../components/RefundProgress";
import { TicketList, TicketStatusLabel, TicketThread } from "../components/TicketThread";
import { useTicketFeed } from "../lib/useTicketFeed";

export function SupportQueueView() {
  const [status, setStatus] = useState<"active" | "closed">("active");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [page, setPage] = useState(0);
  const [draft, setDraft] = useState("");
  const [suggestions] = useState(() => new Map<string, Assistance>());
  const composer = useRef<HTMLTextAreaElement>(null);
  const [refundReason, setRefundReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const feed = useTicketFeed(null, status, selectedId, page, busy);
  const ticket = feed.ticket;
  const canClaim = ticket?.status === "open" || ticket?.status === "waiting";
  const ownsTicket = ticket?.status === "assigned" && !!ticket.assignee_id && ticket.assignee_id === feed.list?.staff_id;
  const assistantKey = JSON.stringify([ticket?.assignee_id, ticket?.id, ticket?.assigned_at,
    ticket?.messages.at(-1)?.id, ticket?.order_id, ticket?.refund?.status]);
  const canRequestRefund = ownsTicket && !!ticket.order_id && !ticket.refund
    && ticket.refund_supported === true;

  function select(id: string | null) {
    setSelectedId(id);
    setDraft("");
    setRefundReason("");
    setError("");
  }

  function filter(next: "active" | "closed") {
    setStatus(next);
    setPage(0);
    select(null);
  }

  async function mutate(action: () => Promise<StaffTicket>, clearDraft = false) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      feed.update(await action());
      if (clearDraft) setDraft("");
    } catch (error) {
      setError(error instanceof Error ? error.message : "工单操作失败。");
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
      setRefundReason("");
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
        {feed.error && <p className="ticket-error ticket-inset" role="alert">{feed.error}</p>}
        <fieldset className="ticket-fieldset" disabled={busy}>
          <TicketList tickets={feed.list?.tickets ?? []} selectedId={selectedId} onSelect={select} page={page} onPage={setPage} />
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
            <TicketThread ticket={ticket} older={feed.older} />
            {error && <p className="ticket-error ticket-inset" role="alert">{error}</p>}
            {ownsTicket && !ticket.order_id && !ticket.refund && (
              <OrderLinkForm key={ticket.id} busy={busy}
                onLink={id => mutate(() => ticketsApi.linkOrder(ticket.id, id))} />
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
                    onChange={event => setRefundReason(event.target.value)} />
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
                  setDraft(text);
                  composer.current?.focus();
                }} />
            )}
            {ownsTicket && (
              <form className="ticket-composer" onSubmit={send}>
                <label className="field">
                  <span>人工回复</span>
                  <textarea ref={composer} rows={3} maxLength={4000} required value={draft} disabled={busy}
                    onChange={event => setDraft(event.target.value)} />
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
