import { MessagesSquare } from "lucide-react";
import type { ConversationSummary } from "../types";

export function ConversationList({ items, activeId, onOpen }: {
  items: ConversationSummary[];
  activeId: string | null;
  onOpen: (id: string) => void;
}) {
  if (!items.length) return <p className="conversation-empty"><MessagesSquare size={26} strokeWidth={1.5} aria-hidden="true" />暂无历史会话</p>;
  return (
    <ul className="conversation-list">
      {items.slice(0, 6).map((item) => (
        <li key={item.id}>
          <button type="button" aria-current={item.id === activeId ? "true" : undefined}
            onClick={() => onOpen(item.id)}>
            <strong>{item.title || "未命名会话"}</strong>
            {item.last_message && <span>{item.last_message}</span>}
          </button>
        </li>
      ))}
    </ul>
  );
}
