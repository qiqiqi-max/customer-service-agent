import { ArrowRightLeft, Flag, StickyNote } from "lucide-react";
import { useEffect, useState } from "react";
import { ticketsApi, type StaffTicket } from "../api/tickets";

type Props = {
  ticket: StaffTicket;
  owned: boolean;
  busy: boolean;
  note: string;
  setNote: (value: string) => void;
  mutate: (action: () => Promise<StaffTicket>) => Promise<boolean>;
};

export function TicketActions({ ticket, owned, busy, note, setNote, mutate }: Props) {
  const [panel, setPanel] = useState<"notes" | "transfer" | null>(null);
  const [team, setTeam] = useState<string[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [recipient, setRecipient] = useState("");
  const [reason, setReason] = useState("");
  const urgent = ticket.priority === "urgent";
  const notes = ticket.notes ?? [];

  useEffect(() => {
    if (!owned || panel !== "transfer") return;
    const controller = new AbortController();
    setTeam(null);
    setRecipient("");
    setFailed(false);
    void ticketsApi.team(ticket.id, controller.signal).then(({ staff_ids }) => {
      if (!controller.signal.aborted) setTeam(staff_ids);
    }).catch(() => {
      if (!controller.signal.aborted) setFailed(true);
    });
    return () => controller.abort();
  }, [ticket.id, owned, panel, attempt]);

  if (!owned && !notes.length && !urgent) return null;
  return (
    <section className="ticket-work" aria-label="工单协作">
      <div className="work-tools">
        {owned ? (
          <button className="btn sm" type="button" aria-pressed={urgent} disabled={busy}
            onClick={() => void mutate(() => ticketsApi.priority(ticket.id, urgent ? "normal" : "urgent"))}>
            <Flag size={14} />{urgent ? "取消加急" : "加急"}
          </button>
        ) : urgent && <strong>已加急</strong>}
        {(owned || !!notes.length) && (
          <button className="btn sm" type="button" disabled={busy} aria-expanded={panel === "notes"}
            onClick={() => setPanel(panel === "notes" ? null : "notes")}>
            <StickyNote size={14} />内部备注{notes.length ? ` · ${notes.length}` : ""}
          </button>
        )}
        {owned && <button className="btn sm" type="button" disabled={busy} aria-expanded={panel === "transfer"}
          onClick={() => setPanel(panel === "transfer" ? null : "transfer")}>
          <ArrowRightLeft size={14} />转交工单
        </button>}
      </div>
      {panel === "notes" && (
        <div className="work-panel">
          <small>仅授权员工可见，客户不会收到。最多显示最近 50 条记录。</small>
          {owned && <form onSubmit={async event => {
            event.preventDefault();
            if (note.trim() && await mutate(() => ticketsApi.note(ticket.id, note.trim()))) setNote("");
          }}>
            <textarea rows={2} aria-label="备注内容" placeholder="记录核实结果或后续安排" maxLength={1000}
              disabled={busy} value={note} onChange={event => setNote(event.target.value)} />
            <button className="btn sm" disabled={busy || !note.trim()}>保存备注</button>
          </form>}
          {!!notes.length && <ol>{notes.map(item => (
            <li key={item.id}>
              <small>{item.kind === "transfer" ? "转交" : "备注"} · {item.author_id} · {new Date(item.created_at * 1000).toLocaleString("zh-CN")}</small>
              <p>{item.content}</p>
            </li>
          ))}</ol>}
        </div>
      )}
      {owned && panel === "transfer" && (
        <div className="work-panel">
          {failed ? <div role="alert">接收人加载失败。<button className="btn sm" type="button"
            onClick={() => setAttempt(value => value + 1)}>重试</button></div>
          : !team ? <small role="status">正在查询接收人…</small>
          : !team.length ? <small>暂无其他有权处理此客户的员工。</small>
          : <form onSubmit={async event => {
            event.preventDefault();
            if (!recipient || !reason.trim()) return;
            if (await mutate(() => ticketsApi.transfer(ticket.id, recipient, reason.trim()))) {
              setReason("");
              setPanel("notes");
            } else setAttempt(value => value + 1);
          }}>
            <label className="field">接收人
              <select required value={recipient} disabled={busy} onChange={event => setRecipient(event.target.value)}>
                <option value="">请选择接收人</option>
                {team.map(id => <option key={id} value={id}>{id}</option>)}
              </select>
            </label>
            <label className="field">转交原因
              <textarea required rows={2} maxLength={300} value={reason} disabled={busy}
                onChange={event => setReason(event.target.value)} />
            </label>
            <small>转交后由接收人回复，未发送的草稿将清除。转交原因仅员工可见。</small>
            <button className="btn primary sm" disabled={busy || !recipient || !reason.trim()}>确认转交</button>
          </form>}
        </div>
      )}
    </section>
  );
}
