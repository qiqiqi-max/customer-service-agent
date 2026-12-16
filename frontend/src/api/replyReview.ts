import { request } from "./client";

export type Reason = "knowledge" | "business" | "wording" | "other";
export type Feedback = {
  verdict: "useful" | "needs_fix" | "resolved";
  reason: Reason | null;
  comment: string;
  author_id: string;
  updated_at: number;
  revision: number;
};
export type ReviewItem = {
  message_id: number;
  created_at: number;
  question: string;
  answer: string;
  evidence: {
    sources: { kind: "faq" | "dify"; title: string; excerpt: string }[];
    tools: { name: string; state: "result" | "empty" | "failed" | "unknown" }[];
    retrieval: "hit" | "empty" | "clarify" | "unknown";
  };
  feedback: Feedback | null;
};
export type ReviewPage = { items: ReviewItem[]; has_more: boolean; can_review: boolean; can_export: boolean };
export type ReviewChange = { verdict: "useful" | "resolved" }
  | { verdict: "needs_fix"; comment: string; reason: Reason };
export type SamplePreview = { question: string; correction: string };
export type Sample = { question: string; required: string; forbidden: string };
export type SampleFile = { version: number; samples: Sample[] };
export type SampleChange = Sample & { revision: number };

const path = (id: string) => `/api/support/tickets/${encodeURIComponent(id)}/ai-review`;

export const replyApi = {
  page(id: string, before: number | undefined, onlyOpen: boolean, signal: AbortSignal) {
    const params = new URLSearchParams({ limit: "10", only_open: String(onlyOpen) });
    if (before) params.set("before_id", String(before));
    return request<ReviewPage>(`${path(id)}?${params}`, { signal, cache: "no-store" });
  },
  save(id: string, messageId: number, revision: number, change: ReviewChange, signal: AbortSignal) {
    return request<Feedback>(`${path(id)}/${messageId}`, {
      method: "POST", body: { ...change, revision }, signal
    });
  },
  samplePreview(id: string, messageId: number, revision: number, signal: AbortSignal) {
    return request<SamplePreview>(`${path(id)}/${messageId}/sample-preview`, {
      method: "POST", body: { revision }, signal
    });
  },
  sample(id: string, messageId: number, change: SampleChange, signal: AbortSignal) {
    return request<SampleFile>(`${path(id)}/${messageId}/sample`, {
      method: "POST", body: change, signal
    });
  }
};
