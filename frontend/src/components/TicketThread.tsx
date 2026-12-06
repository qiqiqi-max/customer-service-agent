import { useEffect, useRef } from "react";
import type { SupportTicket, TicketPreview, TicketStatus } from "../api/tickets";
import { TICKET_PAGE_SIZE } from "../lib/useTicketFeed";

const statuses: Record<TicketStatus, string> = {
  open: "AI 接待中",
  waiting: "等待人工",
  assigned: "人工处理中",
  closed: "已结单"
};

export function TicketStatusLabel({ status }: { status: TicketStatus }) {
  return <span className={`ticket-status is-${status}`} role="status">{statuses[status]}</span>;
}

export function TicketList({ tickets, selectedId, onSelect, page, onPage }: {
  tickets: TicketPreview[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  page: number;
  onPage: (page: number) => void;
}) {
  return (
    <>
      {tickets.length ? (
        <ul className="ticket-list">
          {tickets.map(ticket => (
            <li key={ticket.id}>
              <button type="button" aria-pressed={ticket.id === selectedId} onClick={() => onSelect(ticket.id)}>
                <strong>{ticket.title}</strong>
                <span>{statuses[ticket.status]}{ticket.assignee_id ? ` · ${ticket.assignee_id}` : ""}</span>
              </button>
            </li>
          ))}
        </ul>
      ) : <p className="ticket-empty">暂无工单。</p>}
      {(page > 0 || tickets.length >= TICKET_PAGE_SIZE) && (
        <div className="ticket-pager">
          <button className="btn sm" type="button" disabled={page === 0} onClick={() => onPage(page - 1)}>上一页</button>
          <button className="btn sm" type="button" disabled={tickets.length < TICKET_PAGE_SIZE}
            onClick={() => onPage(page + 1)}>下一页</button>
        </div>
      )}
    </>
  );
}

const senders = { customer: "客户", agent: "智能客服", staff: "人工客服" };

export function TicketThread({ ticket }: { ticket: SupportTicket }) {
  const log = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (log.current) log.current.scrollTop = log.current.scrollHeight;
  }, [ticket.id, ticket.messages.length]);

  return (
    <div className="ticket-thread" role="log" aria-label="对话消息" ref={log}>
      {ticket.messages.map(message => (
        <article className={`ticket-message is-${message.source}`} key={message.id}>
          <div className="ticket-message-meta">
            <strong>{senders[message.source]}</strong>
            {message.author_id && <span>{message.author_id}</span>}
            <time>{new Date(message.created_at * 1000).toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" })}</time>
          </div>
          <p>{message.content}</p>
        </article>
      ))}
    </div>
  );
}
