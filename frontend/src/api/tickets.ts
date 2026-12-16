import type { CustomerRefund, RefundCase } from "./afterSales";
import { request } from "./client";

export type TicketStatus = "open" | "waiting" | "assigned" | "closed";
export type QueueView = "all" | "mine" | "waiting" | "unread" | "urgent" | "needs_fix";
export type TicketNote = {
  id: number;
  author_id: string;
  kind: "note" | "transfer";
  content: string;
  created_at: number;
};
export type TicketMessage = {
  id: number;
  source: "customer" | "agent" | "staff";
  content: string;
  author_id?: string;
  created_at: number;
};

export type TicketPreview = {
  review_pending?: number;
  priority?: "normal" | "urgent";
  waiting_since?: number | null;
  unread_count?: number;
  latest_customer_id?: number | null;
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
export type StaffTicket = SupportTicket & { refund_supported?: boolean; refund?: RefundCase | null; notes?: TicketNote[] };
export type TicketListResponse = { tickets: TicketPreview[]; staff_id?: string };

const customerPath = "/api/customer/tickets";
const staffPath = "/api/support/tickets";
const ticketPath = (base: string, id: string) => `${base}/${encodeURIComponent(id)}`;

export type TicketWindow = (CustomerTicket | StaffTicket) & { has_more: boolean };

export type TicketRunStageName =
  | "memory" | "retrieval" | "model" | "order_check" | "pack_track"
  | "package_track" | "order_refund" | "tool" | "mock";
export type TicketRunStatus = "ok" | "empty" | "error" | "interrupted" | "unknown";
export type TicketRunStage = {
  name: TicketRunStageName;
  duration_ms: number;
  ok?: boolean;
  hits?: number;
  used?: boolean;
};
export type TicketRun = {
  id: number;
  created_at: number;
  status: TicketRunStatus;
  duration_ms: number;
  first_token_ms: number | null;
  input_tokens: number | null;
  output_tokens: number | null;
  cost_cny: number | null;
  question_id: number | null;
  attempt: number | null;
  stages: TicketRunStage[];
};
export type TicketRunsPage = { items: TicketRun[]; has_more: boolean };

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
  runs: (id: string, cursor: { limit?: number; before_id?: number } = {}, signal?: AbortSignal) => {
    const params = new URLSearchParams({ limit: String(cursor.limit ?? 10) });
    if (cursor.before_id !== undefined) params.set("before_id", String(cursor.before_id));
    return request<TicketRunsPage>(`${ticketPath(staffPath, id)}/runs?${params}`, { signal, cache: "no-store" });
  },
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
  staffList: (status: "active" | "closed", offset: number, signal?: AbortSignal, view: QueueView = "all", q = "") => {
    const params = new URLSearchParams({ status, offset: String(offset), limit: "20" });
    if (view !== "all") params.set("view", view);
    if (q) params.set("q", q);
    return request<TicketListResponse>(`${staffPath}?${params}`, { signal, cache: "no-store" });
  },
  team: (id: string, signal: AbortSignal) =>
    request<{ staff_ids: string[] }>(`${ticketPath(staffPath, id)}/team`, { signal, cache: "no-store" }),
  transfer: (id: string, staffId: string, reason: string) =>
    request<StaffTicket>(`${ticketPath(staffPath, id)}/transfer`, { method: "POST", body: { staff_id: staffId, reason } }),
  note: (id: string, content: string) =>
    request<StaffTicket>(`${ticketPath(staffPath, id)}/notes`, { method: "POST", body: { content } }),
  priority: (id: string, priority: "normal" | "urgent") =>
    request<StaffTicket>(`${ticketPath(staffPath, id)}/priority`, { method: "POST", body: { priority } }),
  markRead: (id: string, message_id: number, signal: AbortSignal) =>
    request<{ message_id: number }>(`${ticketPath(staffPath, id)}/read`, { method: "POST", body: { message_id }, signal }),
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
