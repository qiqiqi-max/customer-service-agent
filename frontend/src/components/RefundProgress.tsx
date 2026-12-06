import type { ReactNode } from "react";
import type { CustomerRefund, RefundCase } from "../api/afterSales";
import type { RefundStatus } from "../types";

const statusLabels: Record<RefundStatus, string> = {
  pending_approval: "待审批",
  approved: "已批准",
  executed: "本地订单已标记为已退款",
  rejected: "已拒绝",
  failed: "退款处理失败"
};

export function RefundStatusLabel({ status }: { status: RefundStatus }) {
  return <span className={`ticket-status refund-status is-${status}`}>{statusLabels[status]}</span>;
}

export function RefundExecutionNotice() {
  return <p className="refund-execution-notice">支付渠道到账状态请以实际记录为准。</p>;
}

export function RefundTime({ value }: { value: number }) {
  const date = new Date(value * 1000);
  return <time dateTime={date.toISOString()}>{date.toLocaleString("zh-CN")}</time>;
}

export function RefundProgress({ refund, children }: { refund: CustomerRefund; children?: ReactNode }) {
  return (
    <section className="refund-progress" aria-label="退款进度">
      <div className="refund-heading">
        <h3>退款进度</h3>
        <RefundStatusLabel status={refund.status} />
      </div>
      <dl className="refund-facts">
        <div><dt>更新时间</dt><dd><RefundTime value={refund.updated_at} /></dd></div>
        {refund.reviewed_at != null && <div><dt>复核时间</dt><dd><RefundTime value={refund.reviewed_at} /></dd></div>}
      </dl>
      {refund.status === "executed" && <RefundExecutionNotice />}
      {children}
    </section>
  );
}

export function RefundAudit({ refund }: { refund: RefundCase }) {
  const facts = [
    ["申请人", refund.requested_by],
    ["审批人", refund.approved_by],
    ["拒绝人", refund.rejected_by],
    ["执行人", refund.executed_by],
    ["复核人", refund.reviewed_by]
  ];
  return (
    <>
      <dl className="refund-facts">
        <div><dt>申请时间</dt><dd><RefundTime value={refund.created_at} /></dd></div>
        {facts.map(([label, value]) =>
          value && <div key={label}><dt>{label}</dt><dd>{value}</dd></div>
        )}
      </dl>
      <dl className="refund-notes">
        <div><dt>退款原因</dt><dd>{refund.reason}</dd></div>
        {refund.failure_reason && <div><dt>失败原因</dt><dd>{refund.failure_reason}</dd></div>}
        {refund.review_note && <div><dt>复核说明</dt><dd>{refund.review_note}</dd></div>}
      </dl>
    </>
  );
}
