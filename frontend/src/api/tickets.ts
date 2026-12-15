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
  rating?: number | null;
  status: TicketStatus;
  order_id: string | null;
  assignee_id?: string | null;
  assigned_at?: number | null;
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

export type TicketWindow = (CustomerTicket | StaffTicket) & { has_more: boolean };

export type AssistTone = "standard" | "brief" | "warm";
export type Assistance = {
  message_id: number;
  summary: string;
  intent: string;
  sentiment: string;
  steps: string[];
  reply: string;
  cautions: string[];
  source: "model" | "local";
};

export type TicketCandidate = { id: number; status: "pending_review" | "published" | "rejected" };
export type TicketReview = {
  quality: {
    risk_level: "none" | "low" | "medium" | "high";
    counts: { staff: number; agent: number };
    hit_count: number;
    hits: { message_id: number; source: "staff" | "agent"; keyword: string; category: string }[];
    suggestions: string[];
  };
  candidate: TicketCandidate | null;
};
export type FaqPair = { question_id: number; answer_id: number };

export const ticketsApi = {
  review: (id: string, signal: AbortSignal) =>
    request<TicketReview>(`${ticketPath(staffPath, id)}/review`, { signal, cache: "no-store" }),
  previewFaq: (id: string, body: FaqPair, signal: AbortSignal) =>
    request<{ question: string; answer: string }>(`${ticketPath(staffPath, id)}/faq-preview`, { method: "POST", body, signal }),
  submitFaq: (id: string, body: FaqPair) =>
    request<TicketCandidate>(`${ticketPath(staffPath, id)}/faq`, { method: "POST", body }),
  linkOrder: (id: string, orderId: string) =>
    request<StaffTicket>(`${ticketPath(staffPath, id)}/order`, { method: "POST", body: { order_id: orderId } }),
  customerLinkOrder: (customerKey: string, id: string, orderId: string) =>
    request<CustomerTicket>(`${ticketPath(customerPath, id)}/order`, {
      method: "POST", customerKey, body: { order_id: orderId }
    }),
  assist: (id: string, body: { message_id: number; tone: AssistTone; draft?: string }, signal: AbortSignal) =>
    request<Assistance>(`${ticketPath(staffPath, id)}/assist`, { method: "POST", body, signal }),
  window: (key: string | null, id: string, cursor: { after_id?: number; before_id?: number }, signal: AbortSignal) => {
    const params = new URLSearchParams({ limit: "30" });
    for (const [name, value] of Object.entries(cursor)) params.set(name, String(value));
    const base = key === null ? staffPath : customerPath;
    return request<TicketWindow>(`${ticketPath(base, id)}/messages?${params}`, { customerKey: key ?? undefined, signal, cache: "no-store" });
  },
  customerList: (customerKey: string, offset = 0, signal?: AbortSignal) =>
    request<TicketListResponse>(`${customerPath}?offset=${offset}&limit=20`, { customerKey, signal }),
  customerDetail: (customerKey: string, id: string, signal?: AbortSignal) =>
    request<CustomerTicket>(ticketPath(customerPath, id), { customerKey, signal, cache: "no-store" }),
  rate: (customerKey: string, id: string, score: number) =>
    request<{ rating: number }>(`${ticketPath(customerPath, id)}/rating`, { method: "POST", customerKey, body: { score } }),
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
