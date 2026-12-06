import type { RefundAction, RefundStatus } from "../types";
import { api, request } from "./client";
import { businessKey } from "./credentials";

export type CustomerRefund = {
  id: string;
  order_id: string;
  status: RefundStatus;
  updated_at: number;
  reviewed_at: number | null;
};

export type RefundCase = CustomerRefund & {
  account_id: string;
  ticket_id?: string | null;
  reason: string;
  requested_by: string | null;
  approved_by: string | null;
  rejected_by: string | null;
  executed_by: string | null;
  failure_reason: string | null;
  reviewed_by: string | null;
  review_note: string | null;
  created_at: number;
};

export type PendingFaq = {
  id: number;
  account_id: string;
  question: string;
  created_at: number;
};

export type QueueStatus = "active" | "history";
export type AfterSalesQueue = {
  refunds: RefundCase[];
  faq_candidates: PendingFaq[];
  can_approve_refunds: boolean;
  can_review_faq: boolean;
  refund_supported: boolean;
};

export const AFTER_SALES_PAGE_SIZE = 20;
const queuePath = "/api/support/after-sales";

export const afterSalesApi = {
  list: (status: QueueStatus, page: number, signal: AbortSignal) =>
    request<AfterSalesQueue>(
      `${queuePath}?status=${status}&offset=${page * AFTER_SALES_PAGE_SIZE}&limit=${AFTER_SALES_PAGE_SIZE}`,
      { signal, cache: "no-store" }
    ),
  actOnRefund: (refund: RefundCase, action: RefundAction) =>
    api.refundAction(refund.id, action, refund.account_id, businessKey()),
  reviewFailure: (refundId: string, note: string) =>
    request<{ refund: RefundCase }>(`${queuePath}/refunds/${encodeURIComponent(refundId)}/review-failure`, {
      method: "POST", body: { note }
    })
};
