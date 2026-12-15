import { Headphones, Plus, Send } from "lucide-react";
import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { loadCustomerKey, saveCustomerKey } from "../api/credentials";
import { ticketsApi } from "../api/tickets";
import { RefundProgress } from "../components/RefundProgress";
import { TicketList, TicketStatusLabel, TicketThread } from "../components/TicketThread";
import { ReplyPreference } from "../components/ReplyPreference";
import { OrderLinkForm } from "../components/OrderLinkForm";
import { useTicketFeed } from "../lib/useTicketFeed";

export function CustomerPortal() {
  const [key, setKey] = useState(loadCustomerKey);
  const [draftKey, setDraftKey] = useState("");
  const [signingIn, setSigningIn] = useState(false);
  const [error, setError] = useState("");

  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const candidate = draftKey.trim();
    if (!candidate || signingIn) return;
    setSigningIn(true);
    setError("");
    try {
      await ticketsApi.customerList(candidate);
      saveCustomerKey(candidate);
      setDraftKey("");
      setKey(candidate);
    } catch (error) {
      setError(error instanceof Error ? error.message : "无法进入客服。");
    } finally {
      setSigningIn(false);
    }
  }

  function signOut() {
    saveCustomerKey("");
    setKey("");
  }

  return (
    <main className="customer-portal">
      <header className="customer-header">
        <div className="customer-title"><Headphones size={24} /><h1>在线客服</h1></div>
        {key && <button className="btn" type="button" onClick={signOut}>退出</button>}
      </header>
      {key ? <CustomerTickets key={key} customerKey={key} /> : (
        <form onSubmit={signIn} className="panel customer-login">
          <h2>进入客户会话</h2>
          <label className="field">
            <span>客户访问密钥</span>
            <input type="password" required autoComplete="off" value={draftKey}
              onChange={event => setDraftKey(event.target.value)} />
          </label>
          {error && <p className="ticket-error" role="alert">{error}</p>}
          <button className="btn primary" type="submit" disabled={signingIn || !draftKey.trim()}>
            {signingIn ? "正在验证" : "进入客服"}
          </button>
        </form>
      )}
    </main>
  );
}

function CustomerTickets({ customerKey }: { customerKey: string }) {
  const [selectedId, setSelectedId] = useState<string | null>();
  const [page, setPage] = useState(0);
  const [draft, setDraft] = useState("");
  const [orderId, setOrderId] = useState("");
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState("");
  const feed = useTicketFeed(customerKey, "active", selectedId ?? null, page, busy);
  const ticket = feed.ticket;

  useEffect(() => {
    if (selectedId === undefined && feed.list) setSelectedId(feed.list.tickets[0]?.id ?? null);
  }, [selectedId, feed.list]);

  function select(id: string | null) {
    setSelectedId(id);
    setDraft("");
    setOrderId("");
    setActionError("");
  }

  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!draft.trim() || busy) return;
    setBusy(true);
    setActionError("");
    try {
      const result = selectedId
        ? await ticketsApi.customerMessage(customerKey, selectedId, draft.trim())
        : await ticketsApi.openTicket(customerKey, draft.trim(), orderId.trim());
      feed.update(result);
      if (!selectedId) setPage(0);
      setSelectedId(result.id);
      setDraft("");
      setOrderId("");
    } catch (error) {
      setActionError(error instanceof Error ? error.message : "消息发送失败。");
    } finally {
      setBusy(false);
    }
  }

  async function linkOrder(id: string) {
    if (!ticket || busy) return;
    setBusy(true);
    setActionError("");
    try {
      feed.update(await ticketsApi.customerLinkOrder(customerKey, ticket.id, id));
    } catch (error) {
      setActionError(error instanceof Error ? error.message : "订单关联失败。");
    } finally {
      setBusy(false);
    }
  }

  async function rate(score: number) {
    if (!ticket || busy) return;
    setBusy(true);
    setActionError("");
    try {
      await ticketsApi.rate(customerKey, ticket.id, score);
    } catch (error) {
      setActionError(error instanceof Error ? error.message : "评价失败。");
    } finally {
      setBusy(false);
    }
  }

  async function handoff() {
    if (!selectedId || busy) return;
    setBusy(true);
    setActionError("");
    try {
      feed.update(await ticketsApi.handoff(customerKey, selectedId));
    } catch (error) {
      setActionError(error instanceof Error ? error.message : "转人工失败。");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="ticket-workspace">
      <aside className="panel ticket-sidebar" aria-label="我的会话">
        <div className="panel-head">
          <h2>我的会话</h2>
          <button className="btn sm" type="button" onClick={() => select(null)} disabled={busy}>
            <Plus size={15} /> 新建对话
          </button>
        </div>
        <fieldset className="ticket-fieldset" disabled={busy}>
          <TicketList tickets={feed.list?.tickets ?? []} selectedId={selectedId ?? null}
            onSelect={select} page={page} onPage={setPage} />
        </fieldset>
        <ReplyPreference customerKey={customerKey} />
      </aside>
      <section className="panel ticket-detail" aria-label="客户对话">
        <div className="panel-head">
          <h2>{ticket?.title ?? "客户对话"}</h2>
          {ticket && <TicketStatusLabel status={ticket.status} />}
        </div>
        {feed.error && <p className="ticket-error ticket-inset" role="alert">{feed.error}</p>}
        {ticket?.order_id && <p className="ticket-inset">关联订单 {ticket.order_id}</p>}
        {ticket && <TicketThread ticket={ticket} older={feed.older} />}
        {ticket?.refund && <RefundProgress refund={ticket.refund} />}
        {ticket?.status === "waiting" && <p className="ticket-inset">已进入人工队列，你可以继续补充信息。</p>}
        {ticket?.status === "closed" && <p className="ticket-inset">此会话已结束。有其他问题时可新建对话。</p>}
        {ticket?.status === "closed" && (
          <div className="ticket-rating" role="group" aria-label="服务评价">
            <span>{ticket.rating ? "感谢评价，可修改" : "服务满意度"}</span>
            {[1, 2, 3, 4, 5].map(score => (
              <button key={score} type="button" className={ticket.rating === score ? "btn sm is-active" : "btn sm"}
                aria-pressed={ticket.rating === score} disabled={busy} onClick={() => void rate(score)}>{score} 分</button>
            ))}
          </div>
        )}
        {actionError && <p className="ticket-error ticket-inset" role="alert">{actionError}</p>}
        {ticket && ticket.status !== "closed" && !ticket.order_id && !ticket.refund && (
          <OrderLinkForm key={ticket.id} busy={busy} onLink={linkOrder} />
        )}
        {(selectedId === null || (ticket && ticket.status !== "closed")) && (
          <form className="ticket-composer" onSubmit={send}>
            {selectedId === null && (
              <label className="field">
                <span>订单号（选填）</span>
                <input maxLength={100} value={orderId} onChange={event => setOrderId(event.target.value)} disabled={busy} />
              </label>
            )}
            <label className="field">
              <span>客户消息</span>
              <textarea rows={3} maxLength={4000} required value={draft} disabled={busy}
                onChange={event => setDraft(event.target.value)} />
            </label>
            <div className="ticket-actions">
              {ticket?.status === "open" && <button className="btn" type="button" disabled={busy}
                onClick={() => void handoff()}>转人工</button>}
              <button className="btn primary" type="submit" disabled={busy || !draft.trim()}>
                <Send size={15} />{busy ? "正在处理" : "发送消息"}
              </button>
            </div>
          </form>
        )}
      </section>
    </div>
  );
}
