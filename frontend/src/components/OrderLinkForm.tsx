import { PackagePlus } from "lucide-react";
import { useState } from "react";

export function OrderLinkForm({ busy, onLink }: { busy: boolean; onLink: (id: string) => Promise<void> }) {
  const [expanded, setExpanded] = useState(false);
  const [order, setOrder] = useState("");
  return (
    <div className="order-link">
      {!expanded ? (
        <button className="btn sm" type="button" disabled={busy} onClick={() => setExpanded(true)}>
          <PackagePlus size={16} />补充关联订单
        </button>
      ) : (
        <form onSubmit={event => {
          event.preventDefault();
          if (!busy && order.trim()) void onLink(order.trim());
        }}>
          <label className="field">
            <span>订单号</span>
            <input autoFocus required maxLength={100} placeholder="输入该客户的订单号" disabled={busy}
              value={order} onChange={event => setOrder(event.target.value)} />
          </label>
          <small>系统会核对订单归属，关联后不可更换。</small>
          <div className="ticket-actions">
            <button type="button" className="btn sm" disabled={busy} onClick={() => setExpanded(false)}>取消</button>
            <button type="submit" className="btn sm primary" disabled={busy || !order.trim()}>确认关联</button>
          </div>
        </form>
      )}
    </div>
  );
}
