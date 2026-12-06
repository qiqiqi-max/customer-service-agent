import type { CustomerRefund, RefundCase } from "./afterSales";
import { request } from "./client";

export type TicketStatus = "open" | "waiting" | "assigned" | "closed";
export type TicketMessage = {
  id: number;
  source: "customer" | "agent" | "staff";
  content: string;
  author_id?: string;
  created_at: number;
};

export type TicketPreview = {
  id: string;
  account_id: string;
  title: string;
  status: TicketStatus;
  order_id: string | null;
  assignee_id?: string | null;
  closed_by?: string | null;
  handoff_reason: string | null;
  updated_at: number;
};

export type SupportTicket = TicketPreview & { messages: TicketMessage[] };
export type CustomerTicket = SupportTicket & { refund?: CustomerRefund | null };
export type StaffTicket = SupportTicket & { refund_supported?: boolean; refund?: RefundCase | null };
export type TicketListResponse = { tickets: TicketPreview[]; staff_id?: string };

const customerPath = "/api/customer/tickets";
const staffPath = "/api/support/tickets";
const ticketPath = (base: string, id: string) => `${base}/${encodeURIComponent(id)}`;

export const ticketsApi = {
  customerList: (customerKey: string, offset = 0, signal?: AbortSignal) =>
    request<TicketListResponse>(`${customerPath}?offset=${offset}&limit=20`, { customerKey, signal }),
  customerDetail: (customerKey: string, id: string, signal?: AbortSignal) =>
    request<CustomerTicket>(ticketPath(customerPath, id), { customerKey, signal, cache: "no-store" }),
  openTicket: (customerKey: string, message: string, orderId: string) =>
    request<CustomerTicket>(customerPath, { method: "POST", customerKey,
      body: { message, order_id: orderId || undefined }
    }),
  customerMessage: (customerKey: string, id: string, message: string) =>
    request<CustomerTicket>(`${ticketPath(customerPath, id)}/messages`, { method: "POST", customerKey, body: { message } }),
  handoff: (customerKey: string, id: string) =>
    request<CustomerTicket>(`${ticketPath(customerPath, id)}/handoff`, { method: "POST", customerKey }),
  staffList: (status: "active" | "closed", offset: number, signal?: AbortSignal) =>
    request<TicketListResponse>(`${staffPath}?status=${status}&offset=${offset}&limit=20`, { signal }),
  staffDetail: (id: string, signal?: AbortSignal) =>
    request<StaffTicket>(ticketPath(staffPath, id), { signal, cache: "no-store" }),
  claim: (id: string) => request<StaffTicket>(`${ticketPath(staffPath, id)}/claim`, { method: "POST" }),
  reply: (id: string, message: string) => request<StaffTicket>(`${ticketPath(staffPath, id)}/messages`, {
    method: "POST", body: { message }
  }),
  close: (id: string) => request<StaffTicket>(`${ticketPath(staffPath, id)}/close`, { method: "POST" }),
  requestRefund: (id: string, reason: string) =>
    request<{ refund: RefundCase }>(`${ticketPath(staffPath, id)}/refund`, { method: "POST", body: { reason } })
};
