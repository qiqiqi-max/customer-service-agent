import { useState } from "react";
import type { ChangeEvent, FormEvent } from "react";
import type { ImportCounts } from "../api/admin";

const sample = JSON.stringify({
  products: [{
    language: "zh",
    name: "示例礼盒",
    description: "节日礼盒",
    cover_image: ""
  }],
  orders: [{
    order_id: "EXAMPLE-ORDER-01",
    account_id: "example-account",
    status: "shipped",
    product_name: "示例礼盒",
    tracking_number: "EXAMPLE-TRACK-01"
  }],
  tracking_events: [{
    tracking_number: "EXAMPLE-TRACK-01",
    event_time: "2026-12-06T09:30:00+08:00",
    status: "已揽收",
    location: "上海",
    description: "快递已揽收"
  }]
}, null, 2);

export function BusinessImportForm({ busy, onImport }: {
  busy: boolean;
  onImport: (payload: Record<string, unknown>) => Promise<ImportCounts>;
}) {
  const [json, setJson] = useState("");
  const [reading, setReading] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<ImportCounts | null>(null);

  function changeJson(next: string) {
    setJson(next);
    setError("");
    setResult(null);
  }

  async function readFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.currentTarget.files?.[0];
    event.currentTarget.value = "";
    if (!file) return;
    setReading(true);
    try {
      changeJson(await file.text());
    } catch {
      setResult(null);
      setError("无法读取 JSON 文件。");
    } finally {
      setReading(false);
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (reading || busy || !json.trim()) return;
    setError("");
    setResult(null);
    let payload: unknown;
    try {
      payload = JSON.parse(json.trim());
    } catch {
      setError("JSON 格式无效，请检查后重试。");
      return;
    }
    if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
      setError("JSON 顶层必须是对象。");
      return;
    }
    try {
      setResult(await onImport(payload as Record<string, unknown>));
    } catch (error) {
      setError(error instanceof Error ? error.message : "业务数据导入失败");
    }
  }

  return (
    <section className="panel" aria-labelledby="business-import-title">
      <div className="panel-head">
        <div>
          <h2 id="business-import-title">业务数据导入</h2>
          <p>上传文件或粘贴 JSON，可在同一批次导入商品、订单和物流事件。</p>
        </div>
      </div>
      <form className="panel-body form-stack" onSubmit={submit}>
        <label className="field">
          <span>选择 JSON 文件</span>
          <input className="admin-file-input" type="file" accept=".json,application/json"
            disabled={busy || reading} onChange={readFile} />
        </label>
        <label className="field">
          <span>JSON 数据</span>
          <textarea className="input admin-textarea admin-json" rows={8} value={json}
            spellCheck={false} disabled={busy || reading} onChange={event => changeJson(event.target.value)} />
        </label>
        <details className="admin-import-sample">
          <summary>查看 JSON 示例</summary>
          <pre>{sample}</pre>
        </details>
        {error && <p className="connection-feedback is-error" role="alert">{error}</p>}
        {result && (
          <p className="connection-feedback is-success" role="status">
            导入完成。商品 {result.products} 条，订单 {result.orders} 条，物流事件 {result.tracking_events} 条
          </p>
        )}
        <div className="form-actions">
          <button className="btn primary" type="submit" disabled={busy || reading || !json.trim()}>导入数据</button>
        </div>
      </form>
    </section>
  );
}
