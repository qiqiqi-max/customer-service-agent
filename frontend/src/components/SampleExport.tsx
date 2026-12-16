import { Download, FlaskConical } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { ApiError } from "../api/client";
import { replyApi, type SamplePreview } from "../api/replyReview";

type Props = {
  ticketId: string;
  messageId: number;
  revision: number;
  locked: boolean;
  onClose: () => void;
  onReloadReview: () => void;
};

const PLACEHOLDER = "[已脱敏]";

const normalize = (value: string) => value.normalize("NFKC");
const fold = (value: string) => normalize(value).replace(/\s+/g, "").toLowerCase();
const hasPlaceholder = (value: string) => normalize(value).includes(PLACEHOLDER);
const textLength = (value: string) => Array.from(value).length;

export function SampleExport({ ticketId, messageId, revision, locked, onClose, onReloadReview }: Props) {
  const controller = useRef<AbortController | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [conflict, setConflict] = useState(false);
  const [preview, setPreview] = useState<SamplePreview>();
  const [question, setQuestion] = useState("");
  const [required, setRequired] = useState("");
  const [forbidden, setForbidden] = useState("");
  const [checked, setChecked] = useState(false);
  const questionValue = question.trim();
  const requiredValue = required.trim();
  const forbiddenValue = forbidden.trim();
  const masked = [questionValue, requiredValue, forbiddenValue].some(hasPlaceholder);
  const sampleValid = !masked
    && textLength(questionValue) > 0 && textLength(questionValue) <= 500
    && textLength(requiredValue) > 0 && textLength(requiredValue) <= 100
    && textLength(forbiddenValue) <= 100
    && !(fold(forbiddenValue) && fold(requiredValue).includes(fold(forbiddenValue)));

  useEffect(() => {
    const request = new AbortController();
    controller.current = request;
    setLoading(true);
    setError("");
    setConflict(false);
    queueMicrotask(() => {
      if (request.signal.aborted) return;
      replyApi.samplePreview(ticketId, messageId, revision, request.signal).then(result => {
        if (request.signal.aborted) return;
        setPreview(result);
        setQuestion(result.question);
      }).catch(e => {
        if (request.signal.aborted) return;
        setConflict(e instanceof ApiError && e.status === 409);
        setError(e instanceof Error ? e.message : "样本预览加载失败，请重试。");
      }).finally(() => {
        if (!request.signal.aborted) setLoading(false);
      });
    });
    return () => {
      request.abort();
      controller.current?.abort();
      controller.current = null;
    };
  }, [ticketId, messageId, revision, attempt]);

  function close() {
    controller.current?.abort();
    controller.current = null;
    onClose();
  }

  async function download() {
    if (!preview || !sampleValid || !checked || saving || locked || conflict) return;
    const request = new AbortController();
    controller.current = request;
    setSaving(true);
    setError("");
    try {
      const file = await replyApi.sample(ticketId, messageId, {
        revision,
        question: questionValue,
        required: requiredValue,
        forbidden: forbiddenValue
      }, request.signal);
      if (request.signal.aborted) return;
      const blob = new Blob([JSON.stringify(file, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = "ai-review-sample.json";
      document.body.append(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e) {
      if (request.signal.aborted) return;
      setConflict(e instanceof ApiError && e.status === 409);
      setError(e instanceof Error ? e.message : "评测样本生成失败，请重试。");
    } finally {
      if (!request.signal.aborted) setSaving(false);
      if (controller.current === request) controller.current = null;
    }
  }

  return <section className="reply-sample" aria-label="生成评测样本">
    <h4><FlaskConical size={15} />生成评测样本</h4>
    <small>客户问题中的 {PLACEHOLDER} 等脱敏占位需改写；样本仅用于本地评测，不保存、不训练模型。</small>
    {!preview && <div className="reply-controls">
      <button type="button" className="btn sm" disabled={saving} onClick={close}>取消</button>
    </div>}
    {loading && <small role="status">正在读取脱敏问题…</small>}
    {error && <div role="alert" className="ticket-error">{error}
      {conflict
        ? <button className="btn sm" type="button" onClick={onReloadReview}>重新加载复核</button>
        : preview
          ? <button className="btn sm" type="button"
            disabled={saving || !sampleValid || !checked}
            onClick={() => void download()}>重试下载</button>
          : !loading && <button className="btn sm" type="button"
            onClick={() => setAttempt(value => value + 1)}>重试</button>}
    </div>}
    {preview && <form onSubmit={event => {
      event.preventDefault();
      void download();
    }}>
      <label className="field">客户问题（可改写）
        <textarea required maxLength={500} rows={3} value={question} disabled={locked || saving}
          onChange={event => {
            setQuestion(event.target.value);
            setChecked(false);
          }} />
      </label>
      <div className="reply-sample-note">
        <small>修正建议（只读）</small>
        <p>{preview.correction || "无修正建议"}</p>
      </div>
      <label className="field">必含片段（1-100 字）
        <input type="text" required maxLength={100} value={required} disabled={locked || saving}
          placeholder="回复中必须出现的一段连续文字"
          onChange={event => {
            setRequired(event.target.value);
            setChecked(false);
          }} />
      </label>
      <label className="field">禁用片段（可空，0-100 字）
        <input type="text" maxLength={100} value={forbidden} disabled={locked || saving}
          placeholder="回复中不得出现的文字"
          onChange={event => {
            setForbidden(event.target.value);
            setChecked(false);
          }} />
      </label>
      {masked && <small role="alert">内容仍包含 {PLACEHOLDER} 占位，请改写为通用描述后再下载。</small>}
      {!sampleValid && !masked && (requiredValue || forbiddenValue) && <small>
        必含片段需为 1-100 字的连续文字，且不能包含非空禁用片段（忽略大小写和空格）。
      </small>}
      <label className="reply-sample-check">
        <input type="checkbox" checked={checked} disabled={locked || saving}
          onChange={event => setChecked(event.target.checked)} />
        已核对无个人信息，允许生成样本
      </label>
      <div className="reply-controls">
        <button type="button" className="btn sm" disabled={saving} onClick={close}>取消</button>
        <button className="btn sm primary"
          disabled={!sampleValid || !checked || locked || saving || conflict}>
          <Download size={14} />下载评测样本
        </button>
      </div>
      {saving && <small role="status">正在生成评测样本…</small>}
    </form>}
  </section>;
}
