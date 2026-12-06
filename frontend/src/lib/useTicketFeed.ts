import { useEffect, useState } from "react";
import { ticketsApi } from "../api/tickets";
import type { CustomerTicket, StaffTicket, TicketListResponse } from "../api/tickets";

export const TICKET_PAGE_SIZE = 20;

type TicketFeed<T> = {
  list: TicketListResponse | null;
  ticket: T | null;
  error: string;
  update(ticket: T): void;
  refresh(): void;
};

export function useTicketFeed(
  customerKey: null, status: "active" | "closed", selectedId: string | null,
  page: number, mutating: boolean
): TicketFeed<StaffTicket>;
export function useTicketFeed(
  customerKey: string, status: "active" | "closed", selectedId: string | null,
  page: number, mutating: boolean
): TicketFeed<CustomerTicket>;
export function useTicketFeed(
  customerKey: string | null, status: "active" | "closed", selectedId: string | null,
  page: number, mutating: boolean
): TicketFeed<CustomerTicket | StaffTicket> {
  const [list, setList] = useState<TicketListResponse | null>(null);
  const [detail, setDetail] = useState<CustomerTicket | StaffTicket | null>(null);
  const [error, setError] = useState("");
  const [version, setVersion] = useState(0);

  useEffect(() => {
    if (mutating) return;
    const controller = new AbortController();
    const { signal } = controller;
    let next: number | undefined;

    async function load() {
      try {
        const offset = page * TICKET_PAGE_SIZE;
        const [rows, thread] = await Promise.all([
          customerKey === null ? ticketsApi.staffList(status, offset, signal)
            : ticketsApi.customerList(customerKey, offset, signal),
          selectedId === null ? null : customerKey === null ? ticketsApi.staffDetail(selectedId, signal)
            : ticketsApi.customerDetail(customerKey, selectedId, signal)
        ]);
        if (signal.aborted) return;
        setList(rows);
        setDetail(thread);
        setError("");
      } catch (error) {
        if (signal.aborted) return;
        setList(null);
        setDetail(null);
        setError(error instanceof Error ? error.message : "工单加载失败。");
      } finally {
        if (!signal.aborted) next = window.setTimeout(load, 2500);
      }
    }

    void load();
    return () => {
      controller.abort();
      window.clearTimeout(next);
    };
  }, [customerKey, status, selectedId, page, mutating, version]);

  return {
    list,
    ticket: detail?.id === selectedId ? detail : null,
    error,
    update: setDetail,
    refresh: () => setVersion(current => current + 1)
  };
}
