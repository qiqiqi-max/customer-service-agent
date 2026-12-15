import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "../api/client";
import { ticketsApi } from "../api/tickets";
import { subscribeTickets } from "../api/ticketEvents";
import type { CustomerTicket, QueueView, StaffTicket, TicketListResponse, TicketWindow } from "../api/tickets";

export const TICKET_PAGE_SIZE = 20;

type TicketFeed<T> = {
  list: TicketListResponse | null;
  ticket: (T & { has_more: boolean }) | null;
  error: string;
  update(ticket: T): void;
  refresh(): void;
  older(): void;
};

export function useTicketFeed(
  customerKey: null, status: "active" | "closed", selectedId: string | null,
  page: number, mutating: boolean, view?: QueueView, q?: string
): TicketFeed<StaffTicket>;
export function useTicketFeed(
  customerKey: string, status: "active" | "closed", selectedId: string | null,
  page: number, mutating: boolean
): TicketFeed<CustomerTicket>;
export function useTicketFeed(
  customerKey: string | null, status: "active" | "closed", selectedId: string | null,
  page: number, mutating: boolean, view: QueueView = "all", q = ""
): TicketFeed<CustomerTicket | StaffTicket> {
  const [list, setList] = useState<TicketListResponse | null>(null);
  const [detail, setDetail] = useState<TicketWindow | null>(null);
  const current = useRef<TicketWindow | null>(null);
  const [error, setError] = useState("");
  const [readAttempt, setReadAttempt] = useState(0);
  const [visible, setVisible] = useState(!document.hidden);
  const load = useRef<(older?: boolean) => void>(() => {});
  const refresh = useCallback(() => load.current(), []);

  function save(value: TicketWindow | null) {
    current.current = value;
    setDetail(value);
  }

  useEffect(() => {
    const change = () => setVisible(!document.hidden);
    document.addEventListener("visibilitychange", change);
    return () => document.removeEventListener("visibilitychange", change);
  }, []);

  useEffect(() => {
    if (visible) return subscribeTickets(customerKey, refresh);
  }, [customerKey, visible, refresh]);

  useEffect(() => {
    if (mutating || !visible) return;
    const controller = new AbortController();
    const { signal } = controller;
    let loading = false;
    let queued = false;
    let history = false;
    let retry: number | undefined;

    async function sync(older = false) {
      if (signal.aborted) return;
      if (loading) {
        queued = true;
        history ||= older;
        return;
      }
      loading = true;
      window.clearTimeout(retry);
      try {
        const existing = current.current?.id === selectedId ? current.current : null;
        if (older && existing?.has_more) {
          const first = existing.messages[0].id;
          const previous = await ticketsApi.window(customerKey, existing.id, { before_id: first }, signal);
          if (!signal.aborted) save({ ...existing, messages: [...previous.messages, ...existing.messages],
            has_more: previous.has_more });
          return;
        }
        const offset = page * TICKET_PAGE_SIZE;
        const rows = await (customerKey === null ? ticketsApi.staffList(status, offset, signal, view, q)
          : ticketsApi.customerList(customerKey, offset, signal));
        if (signal.aborted) return;
        setList(rows);
        if (selectedId) {
          let thread = existing;
          while (!signal.aborted) {
            const after = thread?.messages.at(-1)?.id;
            let next: TicketWindow;
            try {
              next = await ticketsApi.window(customerKey, selectedId, after ? { after_id: after } : {}, signal);
              if (!Array.isArray(next.messages)) throw new ApiError("Ticket pagination unavailable", 404);
            } catch (error) {
              if (!(error instanceof ApiError && error.status === 404)) throw error;
              // During rolling updates, older servers may only have the detail endpoint.
              const full = customerKey === null ? await ticketsApi.staffDetail(selectedId, signal)
                : await ticketsApi.customerDetail(customerKey, selectedId, signal);
              if (!signal.aborted) save({ ...full, has_more: false });
              thread = null;
              break;
            }
            if (signal.aborted) return;
            thread = thread && after ? { ...next, messages: [...thread.messages, ...next.messages],
              has_more: thread.has_more } : next;
            if (!after || !next.has_more || !next.messages.length) break;
          }
          if (!signal.aborted && thread) save(thread);
        } else save(null);
        setError("");
      } catch (error) {
        if (signal.aborted) return;
        setError(error instanceof Error ? error.message : "工单加载失败。");
        if (!older) {
          save(null);
          setList(null);
          retry = window.setTimeout(refresh, 5000);
        }
      } finally {
        loading = false;
        if (queued && !signal.aborted) {
          const fetchHistory = history;
          history = queued = false;
          void sync(fetchHistory);
          if (fetchHistory) void sync();
        }
      }
    }

    load.current = sync;
    void sync();
    return () => {
      controller.abort();
      window.clearTimeout(retry);
      load.current = () => {};
    };
  }, [customerKey, status, selectedId, page, mutating, visible, refresh, view, q]);

  const row = customerKey === null ? list?.tickets.find(item => item.id === selectedId) : null;
  const lastLoaded = detail?.id === selectedId ? detail.messages.at(-1)?.id ?? 0 : 0;
  const latest = row?.unread_count && row.latest_customer_id && lastLoaded >= row.latest_customer_id
    ? row.latest_customer_id : null;
  const staffId = list?.staff_id;
  useEffect(() => {
    if (!staffId || !visible || mutating || !selectedId || !latest) return;
    const controller = new AbortController();
    void ticketsApi.markRead(selectedId, latest, controller.signal).then(() => {
      if (controller.signal.aborted) return;
      setList(current => {
        if (!current || current.staff_id !== staffId) return current;
        const tickets = current.tickets.map(item => item.id === selectedId && item.latest_customer_id === latest
          ? { ...item, unread_count: 0 } : item);
        return { ...current, tickets: view === "unread" ? tickets.filter(item => item.unread_count) : tickets };
      });
      if (view === "unread") refresh();
    }).catch(() => {
      if (!controller.signal.aborted) setError("已读状态未同步，请刷新工单。");
    });
    return () => controller.abort();
  }, [staffId, visible, mutating, selectedId, latest, view, refresh, readAttempt]);

  return {
    list, ticket: detail?.id === selectedId ? detail : null, error,
    refresh: () => {
      if (latest) setReadAttempt(value => value + 1);
      refresh();
    },
    older: () => load.current(true),
    update: (ticket: CustomerTicket | StaffTicket) => {
      const keep = current.current?.id === ticket.id ? current.current.messages.length + 1 : 30;
      const size = Math.max(30, keep);
      save({ ...ticket, messages: ticket.messages.slice(-size), has_more: ticket.messages.length > size } as TicketWindow);
    }
  };
}
