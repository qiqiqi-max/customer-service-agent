import { RotateCcw } from "lucide-react";
import { useEffect, useState } from "react";
import { AFTER_SALES_PAGE_SIZE, afterSalesApi } from "../api/afterSales";
import type { AfterSalesQueue, PendingFaq, QueueStatus, RefundCase } from "../api/afterSales";
import { RefundAudit, RefundExecutionNotice, RefundStatusLabel, RefundTime } from "../components/RefundProgress";
import type { RefundAction } from "../types";

type QueueQuery = { status: QueueStatus; page: number };

export function AfterSalesView({ onReviewFaq }: { onReviewFaq: (candidate: PendingFaq) => void }) {
  const [query, setQuery] = useState<QueueQuery>({ status: "active", page: 0 });
  const [queue, setQueue] = useState<AfterSalesQueue | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [actionError, setActionError] = useState("");
  const active = query.status === "active";
  const disabled = loading || busy;

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;

    async function load() {
      try {
        const data = await afterSalesApi.list(query.status, query.page, signal);
        if (!signal.aborted) setQueue(data);
      } catch (error) {
        if (signal.aborted) return;
        setQueue(null);
        setLoadError(error instanceof Error ? error.message : "售后待办加载失败。");
      } finally {
        if (!signal.aborted) setLoading(false);
      }
    }

    void load();
    return () => controller.abort();
  }, [query]);

  function reload(next?: QueueQuery) {
    setLoadError("");
    setLoading(true);
    if (next) {
      setQueue(null);
      setActionError("");
    }
    setQuery(current => next ?? { ...current });
  }

  async function mutate(action: () => Promise<unknown>) {
    if (disabled) return;
    setBusy(true);
    setActionError("");
    try {
      await action();
    } catch (error) {
      setActionError(error instanceof Error ? error.message : "退款操作失败。");
    } finally {
      reload();
      setBusy(false);
    }
  }

  const faqCandidates = active ? queue?.faq_candidates ?? [] : [];
  const refunds = queue?.refunds ?? [];
  const hasNextPage = Math.max(refunds.length, faqCandidates.length) >= AFTER_SALES_PAGE_SIZE;

  return (
    <div className="page">
      <section className="panel" aria-label="退款队列">
        <div className="panel-head">
          <h2>退款队列</h2>
          <button className="icon-btn" type="button" title="刷新售后待办" disabled={disabled}
            onClick={() => { setActionError(""); reload(); }}>
            <RotateCcw size={15} />
          </button>
        </div>
        <div className="ticket-filters">
          <button className={`btn sm ${active ? "is-active" : ""}`} type="button" aria-pressed={active}
            disabled={disabled} onClick={() => !active && reload({ status: "active", page: 0 })}>待处理</button>
          <button className={`btn sm ${active ? "" : "is-active"}`} type="button" aria-pressed={!active}
            disabled={disabled} onClick={() => active && reload({ status: "history", page: 0 })}>处理历史</button>
        </div>
        {loadError && <p className="ticket-error ticket-inset" role="alert">{loadError}</p>}
        {actionError && <p className="ticket-error ticket-inset" role="alert">{actionError}</p>}
        {loading && !queue && <p className="ticket-empty" role="status">正在加载售后待办。</p>}
        {queue?.refund_supported === false && <p className="ticket-inset">当前业务接入暂不支持退款处理。</p>}
        {refunds.length ? (
          <ul className="after-sales-list" aria-busy={disabled}>
            {refunds.map(refund => (
              <RefundQueueItem key={refund.id} refund={refund} disabled={disabled}
                canAct={active && queue?.can_approve_refunds === true && queue.refund_supported === true}
                onAction={action => void mutate(() => afterSalesApi.actOnRefund(refund, action))}
                onReview={note => void mutate(() => afterSalesApi.reviewFailure(refund.id, note))} />
            ))}
          </ul>
        ) : queue?.refund_supported && <p className="ticket-empty">{active ? "暂无待处理退款。" : "暂无退款处理历史。"}</p>}
      </section>
      {active && queue && (
        <section className="panel" aria-label="待审核 FAQ">
          <div className="panel-head"><h2>待审核 FAQ</h2></div>
          {faqCandidates.length ? (
            <ul className="after-sales-list">
              {faqCandidates.map(candidate => (
                <li className="after-sales-entry" key={candidate.id}>
                  <div className="refund-heading">
                    <h3>{candidate.question}</h3>
                    {queue.can_review_faq === true && <button className="btn sm" type="button" disabled={disabled}
                      onClick={() => onReviewFaq(candidate)}>前往审核</button>}
                  </div>
                  <dl className="refund-facts">
                    <div><dt>客户</dt><dd>{candidate.account_id}</dd></div>
                    <div><dt>提交时间</dt><dd><RefundTime value={candidate.created_at} /></dd></div>
                  </dl>
                </li>
              ))}
            </ul>
          ) : <p className="ticket-empty">暂无待审核 FAQ。</p>}
        </section>
      )}
      {(query.page > 0 || hasNextPage) && (
        <div className="ticket-pager" aria-label="售后待办分页">
          <button className="btn sm" type="button" disabled={disabled || query.page === 0}
            onClick={() => reload({ ...query, page: query.page - 1 })}>上一页</button>
          <button className="btn sm" type="button" disabled={disabled || !hasNextPage}
            onClick={() => reload({ ...query, page: query.page + 1 })}>下一页</button>
        </div>
      )}
    </div>
  );
}

function RefundQueueItem({ refund, canAct, disabled, onAction, onReview }: {
  refund: RefundCase;
  canAct: boolean;
  disabled: boolean;
  onAction: (action: RefundAction) => void;
  onReview: (note: string) => void;
}) {
  const [note, setNote] = useState("");
  const canDecide = canAct && refund.status === "pending_approval";
  const canExecute = canAct && refund.status === "approved";
  const canReview = canAct && refund.status === "failed" && refund.reviewed_at == null;
  return (
    <li className="after-sales-entry">
      <div className="refund-heading">
        <h3>订单 {refund.order_id}</h3>
        <RefundStatusLabel status={refund.status} />
      </div>
      <dl className="refund-facts">
        <div><dt>客户</dt><dd>{refund.account_id}</dd></div>
        <div><dt>退款编号</dt><dd>{refund.id}</dd></div>
        {refund.ticket_id && <div><dt>关联工单</dt><dd>{refund.ticket_id}</dd></div>}
        <div><dt>更新时间</dt><dd><RefundTime value={refund.updated_at} /></dd></div>
        {refund.reviewed_at != null && <div><dt>复核时间</dt><dd><RefundTime value={refund.reviewed_at} /></dd></div>}
      </dl>
      <RefundAudit refund={refund} />
      {refund.status === "executed" && <RefundExecutionNotice />}
      {canDecide && (
        <div className="ticket-actions">
          <button className="btn sm" type="button" disabled={disabled} onClick={() => onAction("reject")}>拒绝退款</button>
          <button className="btn sm primary" type="button" disabled={disabled}
            onClick={() => onAction("approve")}>批准退款</button>
        </div>
      )}
      {canExecute && <div className="ticket-actions">
        <button className="btn sm primary" type="button" disabled={disabled} onClick={() => onAction("execute")}>执行退款</button>
      </div>}
      {canReview && (
        <form className="refund-review" onSubmit={event => {
          event.preventDefault();
          if (note.trim()) onReview(note.trim());
        }}>
          <label className="field">
            <span>复核说明</span>
            <textarea rows={2} maxLength={1000} required disabled={disabled} value={note}
              onChange={event => setNote(event.target.value)} />
          </label>
          <div className="ticket-actions">
            <button className="btn sm primary" type="submit" disabled={disabled || !note.trim()}>确认复核</button>
          </div>
        </form>
      )}
    </li>
  );
}
