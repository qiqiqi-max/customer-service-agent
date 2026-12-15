import { ChevronDown, ChevronUp, ClipboardPenLine, RefreshCw, ShieldAlert, Sparkles } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { ticketsApi, type Assistance, type AssistTone, type StaffTicket } from "../api/tickets";
import "../styles/ticket-assistant.css";

interface TicketAssistantProps {
  ticket: StaffTicket;
  draft: string;
  onAdopt: (text: string) => void;
  cacheKey: string;
  cache: Map<string, Assistance>;
  busy: boolean;
}

// The parent remounts this panel whenever the assignee, message or refund changes.
export function TicketAssistant({ ticket, cacheKey, cache, draft, busy, onAdopt }: TicketAssistantProps) {
  const latest = ticket.messages.at(-1);
  const messageId = latest?.id;
  const [assistance, setAssistance] = useState(() => cache.get(cacheKey));
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  const [replace, setReplace] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const runAssist = useCallback(async (tone: AssistTone, seed?: string) => {
    if (!messageId) return;
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    setLoading(true);
    setReplace(null);
    setError(false);
    try {
      const result = await ticketsApi.assist(ticket.id, { message_id: messageId, tone, draft: seed }, controller.signal);
      if (controller.signal.aborted) return;
      if (result.message_id !== messageId || !result.reply || !Array.isArray(result.steps) || !Array.isArray(result.cautions)) {
        throw new Error("无效的工单建议");
      }
      if (!seed) {
        cache.set(cacheKey, result);
        if (cache.size > 40) cache.delete(cache.keys().next().value!);
      }
      setAssistance(result);
    } catch {
      if (!controller.signal.aborted) setError(true);
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }, [cache, cacheKey, messageId, ticket.id]);

  useEffect(() => {
    const timer = messageId && latest?.source !== "staff" && !cache.has(cacheKey)
      ? window.setTimeout(() => void runAssist("standard"), 150) : undefined;
    return () => {
      window.clearTimeout(timer);
      abortRef.current?.abort();
    };
  }, [cache, cacheKey, messageId, latest?.source, runAssist]);

  function adopt() {
    if (!assistance || busy || loading) return;
    if (draft.trim() && draft !== assistance.reply && replace !== draft) {
      setReplace(draft);
      return;
    }
    setReplace(null);
    onAdopt(assistance.reply);
  }

  const disabled = loading || busy || !messageId;
  const seed = draft.trim() || assistance?.reply;
  const auto = messageId && latest?.source !== "staff";
  return (
    <aside className="ticket-assistant" aria-label="智能客服助手" aria-busy={loading}>
      <header className="panel-head">
        <h2><Sparkles size={18} />智能客服助手</h2>
        {assistance && <span className="assist-source">{assistance.source === "model" ? "AI 建议" : "本地建议"}</span>}
        <button type="button" className="icon-btn" aria-label={collapsed ? "展开助手" : "收起助手"}
          aria-expanded={!collapsed} onClick={() => setCollapsed(!collapsed)}>
          {collapsed ? <ChevronDown size={17} /> : <ChevronUp size={17} />}
        </button>
      </header>
      {!collapsed && <div className="assist-body" aria-live="polite">
        {error ? <>
          <p role="alert">暂时无法生成建议，你可以继续手动回复。</p>
          <button type="button" className="btn" disabled={disabled} onClick={() => runAssist("standard")}>重试生成</button>
        </> : assistance ? <>
          <div className="assist-tags"><span>{assistance.intent}</span><span>{assistance.sentiment}</span></div>
          <section><h3>交接摘要</h3><p>{assistance.summary}</p></section>
          <section><h3>建议操作</h3><ol>{assistance.steps.map((step, i) => <li key={i}>{step}</li>)}</ol></section>
          {assistance.cautions.length > 0 && <section className="assist-cautions">
            <h3><ShieldAlert size={15} />风险提醒</h3>
            {assistance.cautions.map((tip, i) => <p key={i}>{tip}</p>)}
          </section>}
          <section className="assist-reply">
            <h3><ClipboardPenLine size={15} />回复草稿</h3>
            <p>{assistance.reply}</p>
            <div className="assist-actions">
              <button type="button" className="btn sm" disabled={disabled} onClick={() => runAssist("brief", seed)}>更简洁</button>
              <button type="button" className="btn sm" disabled={disabled} onClick={() => runAssist("warm", seed)}>更温和</button>
            </div>
          </section>
          {replace === draft ? <>
            <p role="alert">人工回复已有内容，要用草稿替换吗？</p>
            <div className="assist-actions">
              <button type="button" className="btn" onClick={() => setReplace(null)}>取消</button>
              <button type="button" className="btn primary" disabled={disabled} onClick={adopt}>确认替换</button>
            </div>
          </> : <div className="assist-actions">
            <button type="button" className="btn" disabled={disabled} onClick={() => runAssist("standard")}>
              <RefreshCw size={14} />重新生成
            </button>
            <button type="button" className="btn primary" disabled={disabled} onClick={adopt}>采用草稿</button>
          </div>}
          <small>{loading ? "正在更新建议…" : "采用后可继续编辑，由你确认发送。"}</small>
        </> : loading || auto ? <p role="status">正在整理对话和回复建议…</p> : messageId ? <>
          <p>已发送人工回复，等待客户反馈。</p>
          <button type="button" className="btn" disabled={disabled} onClick={() => runAssist("standard")}>生成建议</button>
        </> : <p>暂无可分析的消息。</p>}
      </div>}
    </aside>
  );
}
