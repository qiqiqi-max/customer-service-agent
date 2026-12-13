import { Bot, CheckCircle2, Eye, EyeOff, Loader2, PlugZap } from "lucide-react";
import { FormEvent, useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import {
  clearModelConnection, loadModelConnection, saveModelConnection, validateModelConnection
} from "../api/modelConnection";
import type { ModelConnection, ModelProvider, ModelProviderCatalog } from "../api/modelConnection";

const PROVIDERS: ModelProviderCatalog["providers"] = [
  { id: "volcengine", label: "火山引擎", default_model: "" },
  { id: "deepseek", label: "DeepSeek", default_model: "" },
  { id: "zhipu", label: "智谱", default_model: "" },
  { id: "custom", label: "自定义服务商", default_model: "", base_urls: [] }
];

function sameConnection(a: ModelConnection | null, b: ModelConnection): boolean {
  return !!a && a.provider === b.provider && a.model === b.model.trim() && a.apiKey === b.apiKey.trim()
    && (a.provider !== "custom" || a.baseUrl === b.baseUrl?.trim());
}

export function ModelSettings(props: { onChange: (message: string) => void; accessVersion: number }) {
  const [saved, setSaved] = useState(loadModelConnection);
  const [draft, setDraft] = useState<ModelConnection>(() => saved ?? { provider: "volcengine", model: "", apiKey: "" });
  const [catalog, setCatalog] = useState<ModelProviderCatalog | null>(null);
  const [catalogError, setCatalogError] = useState("");
  const [visible, setVisible] = useState(false);
  const [testing, setTesting] = useState(false);
  const [feedback, setFeedback] = useState<{ kind: "success" | "error" | "info"; text: string } | null>(null);
  const touched = useRef(false);
  const probe = useRef<AbortController | null>(null);
  const customUrls = catalog?.providers.find((item) => item.id === "custom")?.base_urls ?? [];
  const customUnavailable = draft.provider === "custom" && !customUrls.includes(draft.baseUrl ?? "");
  const applied = sameConnection(saved, draft) && !customUnavailable;

  useEffect(() => {
    let cancelled = false;
    setCatalogError("");
    api.modelProviders().then((result) => {
      if (cancelled) return;
      setCatalog(result);
      if (!saved && !touched.current) {
        setDraft({ provider: result.default_provider, apiKey: "",
          model: result.providers.find((item) => item.id === result.default_provider)?.default_model ?? "" });
      }
    }).catch((error: Error) => {
      if (!cancelled) setCatalogError(error.message);
    });
    return () => { cancelled = true; probe.current?.abort(); };
  }, [props.accessVersion]);

  function cancelProbe() {
    probe.current?.abort();
    probe.current = null;
    setTesting(false);
  }

  function updateDraft(patch: Partial<ModelConnection>) {
    touched.current = true;
    cancelProbe();
    setFeedback(null);
    setDraft((current) => ({ ...current, ...patch }));
  }

  function validateSelection(value: ModelConnection) {
    const connection = validateModelConnection(value);
    if (connection.provider === "custom" && !customUrls.includes(connection.baseUrl ?? "")) {
      throw new Error("\u8bf7\u9009\u62e9\u540e\u7aef\u5df2\u5141\u8bb8\u7684\u81ea\u5b9a\u4e49\u5730\u5740\u3002");
    }
    return connection;
  }

  async function testConnection() {
    cancelProbe();
    setFeedback(null);
    let connection: ModelConnection;
    try { connection = validateSelection(draft); }
    catch (error) { setFeedback({ kind: "error", text: (error as Error).message }); return; }
    const controller = new AbortController();
    probe.current = controller;
    setTesting(true);
    try {
      const result = await api.testModel(connection, controller.signal);
      if (probe.current !== controller || controller.signal.aborted) return;
      setFeedback({ kind: "success", text: `连接成功 · ${result.model} · ${result.latency_ms} ms。${sameConnection(saved, connection) ? "当前配置已启用。" : "点击「保存并使用」后生效。"}` });
    } catch (error) {
      if (probe.current === controller && !controller.signal.aborted) {
        setFeedback({ kind: "error", text: (error as Error).message });
      }
    } finally {
      if (probe.current === controller) { setTesting(false); probe.current = null; }
    }
  }

  function handleSave(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    cancelProbe();
    try {
      const connection = saveModelConnection(validateSelection(draft));
      setSaved(connection);
      setDraft(connection);
      setVisible(false);
      setFeedback({ kind: "info", text: "已启用此配置，后续聊天、总结和质检立即使用。可点击「测试连接」确认模型可用。" });
      props.onChange("大模型配置已保存并启用");
    } catch (error) { setFeedback({ kind: "error", text: (error as Error).message }); }
  }

  function restoreDefault() {
    cancelProbe();
    try {
      clearModelConnection();
      const provider = catalog?.default_provider ?? "volcengine";
      setSaved(null);
      setDraft({ provider, apiKey: "", model: catalog?.providers.find((item) => item.id === provider)?.default_model ?? "" });
      setVisible(false);
      setFeedback({ kind: "info", text: "页面模型密钥已清除，后续调用使用服务端默认配置。" });
      props.onChange("已恢复服务端模型配置");
    } catch (error) { setFeedback({ kind: "error", text: (error as Error).message }); }
  }

  return (
    <section className="panel model-settings">
      <div className="panel-head">
        <div className="model-settings-title">
          <span className="model-settings-icon"><Bot size={22} /></span>
          <div><h2>大模型接入</h2><p>配置后，聊天、会话总结和质检会使用你选择的模型</p></div>
        </div>
        <span className={`connection-badge${applied ? " is-active" : ""}`}>{applied ? "已启用" : saved ? "有未保存修改" : "服务端默认"}</span>
      </div>
      <form className="panel-body form-stack" onSubmit={handleSave}>
        <div className="model-fields">
          <label className="field"><span>模型服务商</span>
            <select value={draft.provider} onChange={(event) => {
              const provider = event.target.value as ModelProvider;
              updateDraft({ provider, apiKey: "", baseUrl: provider === "custom" && customUrls.length === 1 ? customUrls[0] : undefined,
                model: catalog?.providers.find((item) => item.id === provider)?.default_model ?? "" });
            }}>
              {(catalog?.providers ?? PROVIDERS).map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
            </select>
          </label>
          <label className="field"><span>{draft.provider === "volcengine" ? "模型 / 接入点 ID" : "模型 ID"}</span>
            <input value={draft.model} onChange={(event) => updateDraft({ model: event.target.value })} placeholder={draft.provider === "volcengine" ? "模型 ID 或 ep- 开头的接入点 ID" : "填写已开通的模型名称"} maxLength={200} required autoComplete="off" />
          </label>
        </div>
        <p className="form-hint">模型 ID 需与你的服务商和账号权限匹配；默认值可按需修改。</p>
        {catalogError && <p className="connection-feedback is-error" role="alert">默认模型加载失败：{catalogError} 也可手动填写模型 ID。</p>}
        {draft.provider === "custom" && <>
          <label className="field"><span>API Base URL</span>
            <select
              value={customUrls.includes(draft.baseUrl ?? "") ? draft.baseUrl : ""}
              onChange={(event) => updateDraft({ baseUrl: event.target.value, apiKey: "" })}
              disabled={!customUrls.length}
              required
            >
              <option value="">\u9009\u62e9\u540e\u7aef\u5df2\u5141\u8bb8\u7684\u5730\u5740</option>
              {customUrls.map((url) => <option key={url} value={url}>{url}</option>)}
            </select>
          </label>
          <p className="form-hint">{customUrls.length
            ? "\u4f7f\u7528 OpenAI \u517c\u5bb9\u7684 Chat Completions \u63a5\u53e3\u3002\u66f4\u6362\u5730\u5740\u4f1a\u6e05\u7a7a\u5df2\u8f93\u5165\u7684 API Key\u3002"
            : "\u6682\u65e0\u53ef\u7528\u5730\u5740\u3002\u8bf7\u7ba1\u7406\u5458\u914d\u7f6e CUSTOM_LLM_BASE_URLS \u540e\u91cd\u542f\u540e\u7aef\u3002"}</p>
        </>}
        <div className="field">
          <label className="model-key-label" htmlFor="model-api-key">大模型 API Key</label>
          <div className="secret-field">
            <input id="model-api-key" type={visible ? "text" : "password"} value={draft.apiKey} onChange={(event) => updateDraft({ apiKey: event.target.value })} placeholder="粘贴所选服务商提供的 API Key" required autoComplete="off" spellCheck={false} maxLength={4096} />
            <button className="icon-btn" type="button" aria-label={visible ? "隐藏模型密钥" : "显示模型密钥"} aria-pressed={visible} onClick={() => setVisible(!visible)}>{visible ? <EyeOff size={17} /> : <Eye size={17} />}</button>
          </div>
        </div>
        <p className="form-hint">配置仅在当前标签页保留，关闭后需要重新填写。测试连接会发送一条简短消息，可能产生少量模型调用费用。</p>
        {feedback && <div className={`connection-feedback is-${feedback.kind}`} role={feedback.kind === "error" ? "alert" : "status"}>
          {feedback.kind === "success" && <CheckCircle2 size={16} />}<span>{feedback.text}</span>
        </div>}
        <div className="model-form-actions">
          <button className="btn ghost" onClick={restoreDefault} type="button">恢复服务端配置</button>
          <div className="form-actions">
            <button className="btn" onClick={() => void testConnection()} type="button" disabled={testing || customUnavailable}>{testing ? <Loader2 size={16} className="spin" /> : <PlugZap size={16} />}{testing ? "正在测试…" : "测试连接"}</button>
            <button className="btn primary" type="submit" disabled={testing || customUnavailable}>保存并使用</button>
          </div>
        </div>
      </form>
    </section>
  );
}
