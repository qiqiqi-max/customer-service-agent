import type { ChatResponse } from "../types";

function validateReply(payload: unknown): ChatResponse {
  if (!payload || typeof payload !== "object" || !("answer" in payload) || typeof payload.answer !== "string") {
    throw new Error("未收到有效回复，请核对会话记录。");
  }
  return payload as ChatResponse;
}

export async function readChat(response: Response, onDelta: (text: string) => void): Promise<ChatResponse> {
  // Older servers return JSON on the same POST. Never retry a chat that may have run tools.
  if (!response.headers.get("content-type")?.includes("application/x-ndjson")) {
    return validateReply(await response.json());
  }
  const reader = response.body?.pipeThrough(new TextDecoderStream()).getReader();
  if (!reader) throw new Error("未收到回复。");
  let buffer = "";
  try {
    while (true) {
      const { value, done } = await reader.read();
      const lines = (buffer + (value ?? "")).split("\n");
      buffer = done ? "" : lines.pop()!;
      for (const line of lines) {
        if (!line.trim()) continue;
        let event;
        try {
          event = JSON.parse(line);
        } catch {
          throw new Error("回复数据不完整，请核对会话记录。");
        }
        if (event?.type === "done") return validateReply(event.response);
        if (event?.type === "error") throw new Error(event.message || "回复中断，请核对会话记录。");
        if (event?.type !== "delta" || typeof event.text !== "string") throw new Error("回复数据格式异常。");
        onDelta(event.text);
      }
      if (done) throw new Error("回复中断，请核对会话记录。");
    }
  } finally {
    void reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
