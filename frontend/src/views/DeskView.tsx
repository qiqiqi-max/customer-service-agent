import { ArrowUpRight, Sparkles, Check, Loader2, ArrowUp } from "lucide-react";
import { FormEvent, KeyboardEvent, useEffect, useRef } from "react";
import { ScenarioArt } from "../components/ScenarioArt";
import { ContextPanel } from "../components/ContextPanel";
import { Popover } from "../components/Popover";
import { SCENARIOS, SUPPORT_FUNCTIONS } from "../data/workbench";
import type {
  ChatMessage,
  ConversationSummary,
  ExecutionRecord,
  Product,
  RefundAction,
  ResultCard,
  ScenarioPreset
} from "../types";

export function DeskView(props: {
  activeScenario: ScenarioPreset;
  contextOpen: boolean;
  conversationId: string | null;
  conversations: ConversationSummary[];
  draft: string;
  executionRecords: ExecutionRecord[];
  isSending: boolean;
  isOpening: boolean;
  messages: ChatMessage[];
  products: Product[];
  resultCards: ResultCard[];
  selectedFunctions: Set<string>;
  selectedProducts: Set<string>;
  streamStopped: string | null;
  streamText: string;
  onCloseContext: () => void;
  onDraftChange: (value: string) => void;
  onOpenConversation: (id: string) => void;
  onPrompt: (prompt: string) => void;
  onScenario: (scenario: ScenarioPreset) => void;
  onSend: (event: FormEvent<HTMLFormElement>) => void;
  onToggleFunction: (key: string) => void;
  onToggleProduct: (name: string) => void;
  onRefundAction: (refundId: string, action: RefundAction) => Promise<void>;
}) {
  const listRef = useRef<HTMLDivElement>(null);
  const formRef = useRef<HTMLFormElement>(null);
  const hasConversation = props.messages.some((item) => item.role === "user" || item.role === "assistant");

  useEffect(() => {
    const list = listRef.current;
    if (list) list.scrollTop = hasConversation ? list.scrollHeight : 0;
  }, [props.messages, props.streamText, props.streamStopped, props.isSending, hasConversation]);

  function insertPrompt(prompt: string) {
    props.onPrompt(prompt);
    formRef.current?.querySelector("textarea")?.focus();
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      formRef.current?.requestSubmit();
    }
  }

  const toolbar = (
    <div className="chat-toolbar">
      <Popover label="场景" value={props.activeScenario.label}>
        {(close) => SCENARIOS.map((scenario) => {
          const selected = scenario.id === props.activeScenario.id;
          return (
            <button
              key={scenario.id}
              className={selected ? "option is-selected" : "option"}
              onClick={() => {
                props.onScenario(scenario);
                close();
              }}
              type="button"
            >
              {selected ? <Check size={16} /> : <span className="option-check" />}
              <span>
                <strong>{scenario.label}</strong>
                <small>{scenario.tone}</small>
              </span>
            </button>
          );
        })}
      </Popover>

      <Popover label="工具" value={`${props.selectedFunctions.size} 项`}>
        <div className="popover-head">切换场景会重置为该场景的默认工具</div>
        {SUPPORT_FUNCTIONS.map((item) => (
          <label key={item.key} className={props.selectedFunctions.has(item.key) ? "option is-selected" : "option"}>
            <input
              checked={props.selectedFunctions.has(item.key)}
              onChange={() => props.onToggleFunction(item.key)}
              type="checkbox"
            />
            <span>
              <strong>{item.label}</strong>
              <small>{item.description}</small>
            </span>
          </label>
        ))}
      </Popover>

      <Popover label="货架" value={`${props.selectedProducts.size}/${props.products.length}`}>
        {props.products.length ? props.products.map((product) => (
          <label key={product.name} className={props.selectedProducts.has(product.name) ? "option is-selected" : "option"}>
            <input
              checked={props.selectedProducts.has(product.name)}
              onChange={() => props.onToggleProduct(product.name)}
              type="checkbox"
            />
            <span>
              <strong>{product.name}</strong>
            </span>
          </label>
        )) : <p className="empty">商品数据暂未载入。</p>}
      </Popover>
      {hasConversation && props.conversationId && <span className="archive-state is-saved">会话已归档</span>}
    </div>
  );

  const commonQuestions = (
    <details className="composer-prompts">
      <summary>常用问题</summary>
      <div className="prompt-chips">
        {props.activeScenario.prompts.map(prompt => (
          <button key={prompt} className="prompt-chip" onClick={() => insertPrompt(prompt)} title={prompt} type="button">
            {prompt}
          </button>
        ))}
      </div>
    </details>
  );

  const composer = (
    <form className="composer" onSubmit={props.onSend} ref={formRef}>
      <label className="sr-only" htmlFor="desk-reply">客户消息</label>
      {hasConversation && commonQuestions}
      <div className="composer-box">
        <Sparkles className="composer-star" size={21} aria-hidden="true" />
        <textarea
          id="desk-reply"
          onChange={(event) => props.onDraftChange(event.target.value)}
          onKeyDown={handleKeyDown}
          placeholder="输入客户消息…"
          rows={2}
          value={props.draft}
        />
        <div className="composer-foot">
          {!hasConversation && toolbar}
          <span className="send-hint">Ctrl + Enter 发送 · Enter 换行</span>
          <button className="btn primary" disabled={props.isSending || props.isOpening || !props.draft.trim()} type="submit">
            {props.isSending ? <Loader2 className="spin" size={16} /> : <ArrowUp size={18} strokeWidth={2.5} />}
            发送
          </button>
        </div>
      </div>
    </form>
  );

  return (
    <div className={hasConversation ? "desk" : "desk is-start"}>
      <section className="chat panel" aria-label="会话内容">
        {hasConversation && toolbar}
        <div className="message-list" ref={listRef} role="log" aria-label="会话消息" aria-live="polite">
          {hasConversation ? (
            props.messages.map((message, index) => (
              <MessageItem key={`${message.role}-${index}`} message={message} />
            ))
          ) : (
            <section className="draft-sheet">
              {props.messages.map((message, index) => (
                <MessageItem key={`${message.role}-${index}`} message={message} />
              ))}
              <div className="scenario-heading">
                <h2>接待场景</h2>
                <span className="archive-state">{props.conversationId ? "会话已归档" : "新会话，发送后归档"}</span>
              </div>
              <div className="prompt-list">
                {SCENARIOS.map(scenario => (
                  <button key={scenario.id} className="prompt-card" data-scenario={scenario.id}
                    onClick={() => {
                      if (scenario.id !== props.activeScenario.id) props.onScenario(scenario);
                      insertPrompt(scenario.prompts[0]);
                    }} type="button">
                    <strong>{scenario.label}</strong>
                    <span>{scenario.prompts[0]}</span>
                    <ScenarioArt id={scenario.id} />
                    <ArrowUpRight className="prompt-arrow" size={17} aria-hidden="true" />
                  </button>
                ))}
              </div>
              {commonQuestions}
            </section>
          )}
          {props.streamText && (
            <div className="msg is-assistant">
              <span className="msg-role">助手</span>
              <div className="bubble" aria-label="正在生成的回复">{props.streamText}</div>
            </div>
          )}
          {props.isSending && !props.streamText && (
            <div className="msg is-assistant">
              <span className="msg-role">助手</span>
              <div className="bubble" aria-label="正在生成回复">
                <span className="typing"><span /><span /><span /></span>
              </div>
            </div>
          )}
          {props.streamStopped && <p className="msg-notice">{props.streamStopped}</p>}
        </div>

        {composer}
      </section>

      <ContextPanel
        activeScenario={props.activeScenario}
        conversationId={props.conversationId}
        conversations={props.conversations}
        executionRecords={props.executionRecords}
        messages={props.messages}
        open={props.contextOpen}
        resultCards={props.resultCards}
        selectedFunctionCount={props.selectedFunctions.size}
        selectedProductCount={props.selectedProducts.size}
        onClose={props.onCloseContext}
        onOpenConversation={props.onOpenConversation}
        onRefundAction={props.onRefundAction}
      />
    </div>
  );
}

function MessageItem({ message }: { message: ChatMessage }) {
  if (message.role === "user" || message.role === "assistant") {
    return (
      <article className={`msg is-${message.role}`}>
        <span className="msg-role">{message.role === "user" ? "客户" : "助手"}</span>
        <div className="bubble">{message.content}</div>
      </article>
    );
  }
  return <p className="msg-notice">{message.content}</p>;
}
