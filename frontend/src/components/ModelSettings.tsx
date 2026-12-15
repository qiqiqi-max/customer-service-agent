import { Bot, CheckCircle2, Eye, EyeOff, Loader2, PlugZap } from "lucide-react";
import { FormEvent, useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import { normalizeBaseUrl, validateModelConnection } from "../api/modelConnection";
import type { ModelConnection, ModelProvider, ModelProviderCatalog } from "../api/modelConnection";

export function ModelSettings(props: { onChange: (message: string) => void }) {
  const [saved, setSaved] = useState<ModelConnection | null>(null);
  const [draft, setDraft] = useState<ModelConnection>({ provider: "volcengine", model: "", apiKey: "" });
  const [saving, setSaving] = useState(false);
  const [catalog, setCatalog] = useState<ModelProviderCatalog | null>(null);
  const [catalogError, setCatalogError] = useState<Error | null>(null);
  const [visible, setVisible] = useState(false);
  const [testing, setTesting] = useState(false);
  const [feedback, setFeedback] = useState<{ kind: "success" | "error" | "info"; text: string } | null>(null);
  const probe = useRef<AbortController | null>(null);
  const custom = catalog?.providers.find((item) => item.id === "custom");
  const customUrls = custom?.base_urls ?? [];
  const address = normalizeBaseUrl(draft.baseUrl ?? "");
  const addressAllowed = !!address && (customUrls.length ? customUrls.includes(address) : !!custom?.allow_manual_url);
  const customUnavailable = draft.provider === "custom" && !addressAllowed;
  const addressError = draft.baseUrl?.trim() && !address
    ? "请填写公网 HTTPS 地址，不能包含密钥、查询参数或片段。"
    : address && customUrls.length && !addressAllowed ? "该地址未获允许，请从建议列表中选择。" : "";
  const addressHint = customUrls.length
    ? "可输入或选择后台允许的地址。更换地址会清空大模型 API Key。"
    : catalog && !custom?.allow_manual_url
      ? "后台尚未开放自定义地址。请联系管理员配置 CUSTOM_LLM_BASE_URLS 并重启后端。"
      : "请填写可信的 OpenAI 兼容服务的公网 HTTPS 地址，可粘贴完整的 /chat/completions 链接。更换地址会清空大模型 API Key。";
  const applied = saved && saved.provider === draft.provider && saved.model === draft.model.trim()
    && !draft.apiKey && (draft.provider !== "custom" || saved.baseUrl === address) && !customUnavailable;

  useEffect(() => {
    let cancelled = false;
    api.modelProviders().then(result => {
      if (cancelled) return;
      setCatalog(result);
      const active = result.active ? { ...result.active, apiKey: "" } : null;
      setSaved(active);
      setDraft(active ?? { provider: result.default_provider, apiKey: "",
        model: result.providers.find(item => item.id === result.default_provider)?.default_model ?? "" });
      if (result.config_error) setFeedback({ kind: "error", text: result.config_error });
    }).catch((error: Error) => {
      if (!cancelled) setCatalogError(error);
    });
    return () => { cancelled = true; probe.current?.abort(); };
  }, []);

  function cancelProbe() {
    probe.current?.abort();
    probe.current = null;
    setTesting(false);
  }

  function updateDraft(patch: Partial<ModelConnection>) {
    cancelProbe();
    setFeedback(null);
    setDraft((current) => ({ ...current, ...patch }));
  }

  function validateSelection(value: ModelConnection) {
    const connection = validateModelConnection(value);
    if (connection.provider === "custom" && !addressAllowed) {
      throw new Error(addressError || "请先确认后台访问权限和可用的接口地址。");
    }
    return connection;
  }

  async function testConnection() {
    cancelProbe();
    setFeedback(null);
    let connection: ModelConnection | undefined;
    try { connection = applied ? undefined : validateSelection(draft); }
    catch (error) { setFeedback({ kind: "error", text: (error as Error).message }); return; }
    const controller = new AbortController();
    probe.current = controller;
    setTesting(true);
    try {
      const result = await api.testModel(connection, controller.signal);
      if (probe.current !== controller || controller.signal.aborted) return;
      setFeedback({ kind: "success", text: `连接成功 · ${result.model} · ${result.latency_ms} ms。${applied ? "当前配置已启用。" : "点击「保存并使用」后生效。"}` });
    } catch (error) {
      if (probe.current === controller && !controller.signal.aborted) {
        setFeedback({ kind: "error", text: (error as Error).message });
      }
    } finally {
      if (probe.current === controller) { setTesting(false); probe.current = null; }
    }
  }

  async function handleSave(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    cancelProbe();
    setSaving(true);
    try {
      const connection = validateSelection(draft);
      await api.saveModel(connection);
      const redacted = { ...connection, apiKey: "" };
      setSaved(redacted);
      setDraft(redacted);
      setVisible(false);
      setFeedback({ kind: "success", text: "已保存。所有客服和后台工单的后续请求将使用此模型。" });
      props.onChange("团队模型已更新");
    } catch (error) { setFeedback({ kind: "error", text: (error as Error).message }); }
    finally { setSaving(false); }
  }

  async function restoreDefault() {
    if (!window.confirm("清除团队模型配置并恢复服务器环境默认值？此操作会影响所有客服及后台工单。")) return;
    cancelProbe();
    setSaving(true);
    try {
      await api.restoreModel();
      const provider = catalog?.default_provider ?? "volcengine";
      setSaved(null);
      setDraft({ provider, apiKey: "", model: catalog?.providers.find(item => item.id === provider)?.default_model ?? "" });
      setVisible(false);
      setFeedback({ kind: "info", text: "已恢复服务器默认模型。" });
      props.onChange("已恢复服务器默认模型");
    } catch (error) { setFeedback({ kind: "error", text: (error as Error).message }); }
    finally { setSaving(false); }
  }

  return (
    <section className="panel model-settings">
      <div className="panel-head">
        <div className="model-settings-title">
          <span className="model-settings-icon"><Bot size={22} /></span>
          <div><h2>大模型接入</h2><p>全体客服的聊天、总结、质检和后台工单共用此模型</p></div>
        </div>
        <span className={`connection-badge${applied ? " is-active" : ""}`}>{applied ? "已启用" : saved ? "有未保存修改" : "服务端默认"}</span>
      </div>
      {catalogError && <p className="connection-feedback is-error" role="alert">{catalogError.message}</p>}
      {!catalog && !catalogError && <p className="panel-body" role="status">正在加载配置…</p>}
      {catalog && <form className="panel-body" onSubmit={handleSave}>
        <fieldset className="form-stack" disabled={saving}>
          <div className="model-fields">
            <label className="field"><span>模型服务商</span>
              <select value={draft.provider} onChange={(event) => {
                const provider = event.target.value as ModelProvider;
                updateDraft({ provider, apiKey: "", baseUrl: provider === "custom" && customUrls.length === 1 ? customUrls[0] : undefined,
                  model: catalog?.providers.find((item) => item.id === provider)?.default_model ?? "" });
              }}>
                {catalog.providers.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
              </select>
            </label>
            <label className="field"><span>{draft.provider === "volcengine" ? "模型 / 接入点 ID" : "模型 ID"}</span>
              <input value={draft.model} onChange={(event) => updateDraft({ model: event.target.value })} placeholder={draft.provider === "volcengine" ? "模型 ID 或 ep- 开头的接入点 ID" : "填写已开通的模型名称"} maxLength={200} required autoComplete="off" />
            </label>
          </div>
          <p className="form-hint">模型 ID 需与你的服务商和账号权限匹配；默认值可按需修改。</p>
          {draft.provider === "custom" && <>
            <label className="field"><span>API Base URL</span>
              <input
                type="url" value={draft.baseUrl ?? ""} placeholder="https://api.example.com/v1"
                list={customUrls.length ? "model-base-urls" : undefined}
                onChange={(event) => updateDraft({ baseUrl: event.target.value, apiKey: "" })}
                aria-describedby="model-url-hint" aria-invalid={!!addressError}
                maxLength={512} required autoComplete="off" spellCheck={false}
              />
            </label>
            {customUrls.length > 0 && <datalist id="model-base-urls">
              {customUrls.map((url) => <option key={url} value={url} />)}
            </datalist>}
            <p id="model-url-hint" className={addressError ? "connection-feedback is-error" : "form-hint"}>
              {addressError || addressHint}
            </p>
          </>}
          <div className="field">
            <label className="model-key-label" htmlFor="model-api-key">大模型 API Key</label>
            <div className="secret-field">
              <input id="model-api-key" type={visible ? "text" : "password"} value={draft.apiKey} onChange={(event) => updateDraft({ apiKey: event.target.value })} placeholder={applied ? "已加密保存，输入新密钥可替换" : "粘贴所选服务商提供的 API Key"} required={!applied} autoComplete="off" spellCheck={false} maxLength={4096} />
              <button className="icon-btn" type="button" aria-label={visible ? "隐藏模型密钥" : "显示模型密钥"} aria-pressed={visible} onClick={() => setVisible(!visible)}>{visible ? <EyeOff size={17} /> : <Eye size={17} />}</button>
            </div>
          </div>
          <p className="form-hint">密钥在服务器加密保存，客服无法查看。测试连接会发送一条简短消息，可能产生调用费用。</p>
          {feedback && <div className={`connection-feedback is-${feedback.kind}`} role={feedback.kind === "error" ? "alert" : "status"}>
            {feedback.kind === "success" && <CheckCircle2 size={16} />}<span>{feedback.text}</span>
          </div>}
          <div className="model-form-actions">
            <button className="btn ghost" onClick={restoreDefault} disabled={!saved && !catalog.config_error} type="button">恢复服务端配置</button>
            <div className="form-actions">
              <button className="btn" onClick={() => void testConnection()} type="button" disabled={testing || customUnavailable}>{testing ? <Loader2 size={16} className="spin" /> : <PlugZap size={16} />}{testing ? "正在测试…" : "测试连接"}</button>
              <button className="btn primary" type="submit" disabled={testing || customUnavailable || !!applied}>{saving ? "正在保存…" : "保存并使用"}</button>
            </div>
          </div>
        </fieldset>
      </form>}
    </section>
  );
}
