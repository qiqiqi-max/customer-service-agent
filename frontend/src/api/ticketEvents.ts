import { staffSession } from "./credentials";

// Native EventSource cannot attach the customer/staff credential headers.
export function subscribeTickets(key: string | null, refresh: () => void) {
  let stopped = false;
  let cursor = "";
  let controller: AbortController | undefined;
  let retry: number | undefined;
  let watchdog: number | undefined;
  let fallback: number | undefined;

  function poll() {
    if (fallback === undefined) fallback = window.setInterval(refresh, 2500);
  }

  async function connect() {
    const current = new AbortController();
    controller = current;
    const headers = new Headers({ Accept: "text/event-stream" });
    if (key === null) headers.set("X-Staff-Session", staffSession());
    else headers.set("X-Customer-Key", key);
    if (cursor) headers.set("Last-Event-ID", cursor);
    const path = key === null ? "/api/support/tickets/events" : "/api/customer/tickets/events";
    watchdog = window.setTimeout(() => current.abort(), 5000);
    try {
      const response = await fetch(path, { headers, signal: current.signal });
      if (!response.ok || !response.body || !response.headers.get("Content-Type")?.includes("text/event-stream")) {
        throw new Error("Event stream unavailable");
      }
      const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
      let buffer = "";
      while (!stopped) {
        const { value, done } = await reader.read();
        if (done || stopped) break;
        window.clearTimeout(watchdog);
        watchdog = window.setTimeout(() => current.abort(), 35000);
        buffer = (buffer + value).replace(/\r\n/g, "\n");
        let boundary;
        while ((boundary = buffer.indexOf("\n\n")) !== -1) {
          const frame = buffer.slice(0, boundary);
          buffer = buffer.slice(boundary + 2);
          const id = /^id: *(\d+)$/m.exec(frame)?.[1];
          if (!id) continue;
          cursor = id;
          if (/^event: ready$/m.test(frame)) {
            window.clearInterval(fallback);
            fallback = undefined;
          }
          refresh();
        }
      }
    } catch {
      // The regular ticket requests display actionable errors, including expired credentials.
    } finally {
      window.clearTimeout(watchdog);
      current.abort();
      if (!stopped) {
        poll();
        retry = window.setTimeout(connect, 5000);
      }
    }
  }

  void connect();
  return () => {
    stopped = true;
    controller?.abort();
    window.clearTimeout(watchdog);
    window.clearTimeout(retry);
    window.clearInterval(fallback);
  };
}
