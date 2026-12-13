import { useEffect, useState } from "react";
import { request } from "../api/client";

type Preference = { style: "brief" | "detailed" | null; expires_at: number | null };
const endpoint = "/api/customer/preferences";

export function ReplyPreference({ customerKey }: { customerKey: string }) {
  const [value, setValue] = useState<Preference>();
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    const control = new AbortController();
    request<Preference>(endpoint, { customerKey, signal: control.signal }).then(setValue).catch(() => {
      if (!control.signal.aborted) setError("暂时无法读取回复偏好");
    });
    return () => control.abort();
  }, [customerKey]);

  async function change(style: string) {
    setSaving(true);
    setError("");
    try {
      setValue(await request<Preference>(endpoint, {
        customerKey, method: "POST", body: { style: style || null }
      }));
    } catch {
      setError("设置未保存，请稍后重试");
    } finally {
      setSaving(false);
    }
  }

  return <label className="field ticket-preference">
    <span>AI 回复偏好</span>
    <select value={value?.style ?? ""} disabled={!value || saving} onChange={e => void change(e.target.value)}>
      <option value="">默认 · 不记忆</option>
      <option value="brief">简洁 · 保存 30 天</option>
      <option value="detailed">详细 · 保存 30 天</option>
    </select>
    <small>{error || (value?.expires_at
      ? `保存至 ${new Date(value.expires_at * 1000).toLocaleDateString("zh-CN")}，选默认可删除`
      : "仅保存所选风格，适用于本账号的工单")}</small>
  </label>;
}
