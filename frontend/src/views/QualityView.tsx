import { Archive, FileText, Gauge } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { FAQCandidateRecord, FAQReview, QualityReviewRecord } from "../types";

export function QualityView(props: {
  faqResult: string;
  faqScore: number;
  quality: string;
  qualityKeywords: string;
  summary: string;
  onFaqScore: (value: number) => void;
  onKeywords: (value: string) => void;
  onQuality: () => void;
  onSaveFaq: () => void;
  canReviewFaq: boolean;
  onReviewFaq: (id: number, review: FAQReview) => Promise<void>;
  onSummary: () => void;
  qualityReviews: QualityReviewRecord[];
  faqCandidates: FAQCandidateRecord[];
  focusedFaqId?: number;
  onShowAllFaq: () => void;
}) {
  return (
    <div className="page">
      <div className="split">
        <section className="panel">
          <div className="panel-head">
            <div>
              <h2>会话总结</h2>
              <p>基于当前接待台的对话生成</p>
            </div>
            <button className="btn" onClick={props.onSummary} type="button">
              <FileText size={15} />
              生成
            </button>
          </div>
          <div className="panel-body">
            <pre className="output-box">{props.summary}</pre>
          </div>
        </section>

        <section className="panel">
          <div className="panel-head">
            <div>
              <h2>回复质检</h2>
              <p>检查回复中是否命中风险关键词</p>
            </div>
            <button className="btn" onClick={props.onQuality} type="button">
              <Gauge size={15} />
              检查
            </button>
          </div>
          <div className="panel-body">
            <label className="field">
              <span>质检关键词</span>
              <input value={props.qualityKeywords} onChange={(event) => props.onKeywords(event.target.value)} />
            </label>
            <pre className="output-box">{props.quality}</pre>
          </div>
        </section>
      </div>

      <section className="panel">
        <div className="panel-head">
          <div>
            <h2>FAQ 沉淀</h2>
            <p>把最近一轮客户问题和助手回复保存为 FAQ 候选</p>
          </div>
          <button className="btn primary" onClick={props.onSaveFaq} type="button">
            <Archive size={15} />
            保存
          </button>
        </div>
        <div className="panel-body">
          <div className="field">
            <span id="faq-score-label">满意度评分：{props.faqScore}</span>
            <div className="score-row" role="radiogroup" aria-labelledby="faq-score-label">
              {[1, 2, 3, 4, 5].map((score) => (
                <button
                  aria-checked={props.faqScore === score}
                  className={props.faqScore === score ? "score-btn is-selected" : "score-btn"}
                  key={score}
                  onClick={() => props.onFaqScore(score)}
                  role="radio"
                  type="button"
                >
                  {score}
                </button>
              ))}
            </div>
          </div>
          <pre className="output-box">{props.faqResult}</pre>
        </div>
      </section>

      <div className="split">
        <section className="panel">
          <div className="panel-head">
            <h2>最近质检</h2>
            <span className="badge">{props.qualityReviews.length}</span>
          </div>
          {props.qualityReviews.length ? (
            <div className="record-list">
              {props.qualityReviews.slice(0, 8).map((item) => (
                <div className="record-row" key={item.id}>
                  <strong>{item.structured_result?.risk_level ?? "未评级"}</strong>
                  <span title={item.result || item.content}>{item.result || item.content || "无内容"}</span>
                </div>
              ))}
            </div>
          ) : (
            <div className="panel-body"><p className="empty">暂无历史质检记录。</p></div>
          )}
        </section>

        <section className="panel">
          <div className="panel-head">
            <h2>FAQ 候选</h2>
            {props.focusedFaqId === undefined
              ? <span className="badge">{props.faqCandidates.length}</span>
              : <button className="btn sm" type="button" onClick={props.onShowAllFaq}>查看全部候选</button>}
          </div>
          {props.faqCandidates.length ? (
            <div className="record-list">
              {props.faqCandidates.map(item => (
                <FaqCandidate key={item.id} item={item} canReview={props.canReviewFaq}
                  focused={props.focusedFaqId === item.id} onReview={props.onReviewFaq} />
              ))}
            </div>
          ) : (
            <div className="panel-body"><p className="empty">暂无 FAQ 候选。</p></div>
          )}
        </section>
      </div>
    </div>
  );
}

const faqStatuses: Record<string, string> = {
  pending_review: "待审核",
  published: "已发布",
  approved: "历史发布",
  rejected: "已拒绝"
};

function FaqCandidate({ item, canReview, focused, onReview }: {
  item: FAQCandidateRecord;
  canReview: boolean;
  focused: boolean;
  onReview: (id: number, review: FAQReview) => Promise<void>;
}) {
  const row = useRef<HTMLDivElement>(null);
  const [editing, setEditing] = useState(focused);
  const [question, setQuestion] = useState(item.question);
  const [answer, setAnswer] = useState(item.answer);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const pending = canReview && item.status === "pending_review";

  useEffect(() => {
    if (focused) row.current?.scrollIntoView({ block: "nearest" });
  }, [focused]);

  async function review(decision: FAQReview) {
    setBusy(true);
    setError("");
    try {
      await onReview(item.id, decision);
      setEditing(false);
    } catch (error) {
      setError(error instanceof Error ? error.message : "FAQ 审核失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="faq-record" ref={row}>
      <div className="record-row">
        <strong>{faqStatuses[item.status] ?? item.status}</strong>
        <span title={item.question}>{item.question}</span>
        {pending && (
          <button className="btn sm" aria-expanded={editing} onClick={() => setEditing(!editing)} type="button">
            {editing ? "收起" : "审核"}
          </button>
        )}
      </div>
      {pending && editing && (
        <form className="faq-review-form" onSubmit={event => {
          event.preventDefault();
          void review({ action: "publish", question, answer });
        }}>
          <p>发布前请去掉姓名、地址和客户专属信息。</p>
          <label className="field">
            <span>问题</span>
            <input required maxLength={100} value={question} onChange={event => setQuestion(event.target.value)} />
          </label>
          <label className="field">
            <span>答案</span>
            <textarea required maxLength={500} rows={4} value={answer} onChange={event => setAnswer(event.target.value)} />
          </label>
          {error && <p role="alert">{error}</p>}
          <div className="faq-review-actions">
            <button className="btn sm" disabled={busy} onClick={() => void review({ action: "reject" })} type="button">拒绝</button>
            <button className="btn sm primary" disabled={busy || !question.trim() || !answer.trim()} type="submit">批准并发布</button>
          </div>
        </form>
      )}
    </div>
  );
}
