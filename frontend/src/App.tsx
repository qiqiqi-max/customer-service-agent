import { ConversationList } from "./components/ConversationList";
import { CircleUserRound, LogOut, ChartColumn, ClipboardCheck, ClipboardList, Headphones, History, MessageSquareText, PackageCheck, PanelRight, Plus, RotateCcw, Settings, Undo2, UsersRound } from "lucide-react";
import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import type { Staff } from "./api/credentials";
import { api } from "./api/client";
import type { PendingFaq } from "./api/afterSales";
import { DEFAULT_ACCOUNT_ID, FUNCTION_LABELS, SCENARIOS } from "./data/workbench";
import { botUsageToInsights, collectInsights, updateRefundResult } from "./lib/insights";
import { useMediaQuery } from "./lib/useMediaQuery";
import type {
  ChatMessage,
  ChatResponse,
  ConversationSummary,
  ExecutionRecord,
  FAQCandidateRecord,
  FAQReview,
  QualityReviewRecord,
  Product,
  RefundAction,
  ResultCard,
  ScenarioPreset
} from "./types";
import { AdminManagementView } from "./views/AdminManagementView";
import { AfterSalesView } from "./views/AfterSalesView";
import { DeskView } from "./views/DeskView";
import { OperationsView } from "./views/OperationsView";
import { HistoryView } from "./views/HistoryView";
import { ProductsView } from "./views/ProductsView";
import { QualityView } from "./views/QualityView";
import { SettingsView } from "./views/SettingsView";
import { SupportQueueView } from "./views/SupportQueueView";

const viewItems = [
  { id: "desk", label: "客户接待", title: "客户接待", subtitle: "接待工作台", icon: MessageSquareText },
  { id: "support", label: "客服待办", title: "客服待办", subtitle: "查看客户工单和人工接待进度", icon: ClipboardList },
  { id: "after-sales", label: "售后待办", title: "售后待办", subtitle: "处理退款申请和待审核 FAQ", icon: Undo2 },
  { id: "history", label: "历史会话", title: "历史会话", subtitle: "查询与管理接待记录", icon: History },
  { id: "products", label: "商品货架", title: "商品货架", subtitle: "管理推荐商品与服务能力", icon: PackageCheck },
  { id: "quality", label: "质检复盘", title: "质检复盘", subtitle: "会话质检与知识沉淀", icon: ClipboardCheck },
  { id: "management", label: "员工与业务管理", title: "员工与业务管理", subtitle: "成员权限与商品、订单、物流数据", icon: UsersRound },
  { id: "operations", label: "运营看板", title: "运营看板", subtitle: "服务质量与模型用量", icon: ChartColumn },
  { id: "settings", label: "接入配置", title: "接入配置", subtitle: "统一管理团队使用的大模型", icon: Settings }
] as const;

type ViewId = (typeof viewItems)[number]["id"];

export function App({ staff, onLogout, onPassword }: { staff: Staff; onLogout: () => void; onPassword: () => void }) {
  const [activeView, setActiveView] = useState<ViewId>("desk");
  const [activeScenarioId, setActiveScenarioId] = useState(SCENARIOS[0].id);
  const [accountId, setAccountId] = useState(staff.accounts[0] ?? DEFAULT_ACCOUNT_ID);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [products, setProducts] = useState<Product[]>([]);
  const [selectedProducts, setSelectedProducts] = useState<Set<string>>(new Set());
  const [selectedFunctions, setSelectedFunctions] = useState<Set<string>>(
    new Set(SCENARIOS[0].functions)
  );
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [conversationPage, setConversationPage] = useState(1);
  const [conversationPageSize, setConversationPageSize] = useState(20);
  const [conversationTotal, setConversationTotal] = useState(0);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [draft, setDraft] = useState("");
  const [isSending, setIsSending] = useState(false);
  const [streamText, setStreamText] = useState("");
  const [streamStopped, setStreamStopped] = useState<string | null>(null);
  const streamRequest = useRef<AbortController | null>(null);
  const streamFrame = useRef<number | null>(null);
  const streamDraft = useRef("");
  const [isOpening, setIsOpening] = useState(false);
  const conversationScope = useRef(0);
  const productsRequest = useRef(0);
  const conversationListRequest = useRef(0);
  const qualityHistoryRequest = useRef(0);
  const [health, setHealth] = useState<"online" | "offline" | "checking">("checking");
  const [resultCards, setResultCards] = useState<ResultCard[]>([]);
  const [executionRecords, setExecutionRecords] = useState<ExecutionRecord[]>([]);
  const [summary, setSummary] = useState("暂无会话总结。");
  const [quality, setQuality] = useState("暂无质检记录。");
  const [faqResult, setFaqResult] = useState("暂无 FAQ 沉淀。");
  const [qualityKeywords, setQualityKeywords] = useState("夸大承诺、绝对化用语、服务态度");
  const [faqScore, setFaqScore] = useState(5);
  const [notice, setNotice] = useState<string | null>(null);
  const [qualityReviews, setQualityReviews] = useState<QualityReviewRecord[]>([]);
  const [faqCandidates, setFaqCandidates] = useState<FAQCandidateRecord[]>([]);
  const [canReviewFaq, setCanReviewFaq] = useState(false);
  const [focusedFaqId, setFocusedFaqId] = useState<number>();
  const isWide = useMediaQuery("(min-width: 1200px)");
  const [contextOpen, setContextOpen] = useState(false);
  const inConversation = messages.some(item => item.role !== "system");

  const activeScenario = useMemo(
    () => SCENARIOS.find((item) => item.id === activeScenarioId) ?? SCENARIOS[0],
    [activeScenarioId]
  );
  const activeViewItem = useMemo(
    () => viewItems.find((item) => item.id === activeView) ?? viewItems[0],
    [activeView]
  );
  const healthLabel = health === "online" ? "后端在线" : health === "checking" ? "检查中" : "后端离线";

  const latestUserMessage = [...messages].reverse().find((item) => item.role === "user");
  const latestAssistantMessage = [...messages].reverse().find((item) => item.role === "assistant");
  const selectedProductNames = Array.from(selectedProducts);
  const selectedFunctionKeys = Array.from(selectedFunctions);

  useEffect(() => {
    refreshHealth();
    loadProducts();
    loadConversations(accountId, 1, conversationPageSize);
  }, []);

  useEffect(() => {
    return () => {
      streamRequest.current?.abort();
      if (streamFrame.current !== null) cancelAnimationFrame(streamFrame.current);
    };
  }, []);

  // The context panel is docked on wide screens and a drawer on narrow ones.
  useEffect(() => {
    setContextOpen(isWide && inConversation);
  }, [isWide, inConversation]);

  useEffect(() => {
    if (!contextOpen || isWide) return;
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") setContextOpen(false);
    }
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [contextOpen, isWide]);

  useEffect(() => {
    if (activeView === "quality" && accountId.trim()) void loadQualityHistory();
  }, [activeView, accountId, conversationId, focusedFaqId]);

  async function refreshHealth() {
    setHealth("checking");
    try {
      await api.health();
      setHealth("online");
    } catch {
      setHealth("offline");
    }
  }

  async function loadProducts(preserveSelection = false) {
    const request = ++productsRequest.current;
    const previousNames = preserveSelection ? new Set(products.map(item => item.name)) : null;
    try {
      const payload = await api.products();
      if (request !== productsRequest.current) return;
      const nextProducts = payload.products ?? [];
      setProducts(nextProducts);
      setSelectedProducts(current => new Set(nextProducts
        .map(item => item.name)
        .filter(name => !previousNames?.has(name) || current.has(name))));
    } catch (error) {
      if (request !== productsRequest.current) return;
      showNotice(error instanceof Error ? error.message : "商品数据加载失败");
    }
  }

  async function loadConversations(nextAccountId = accountId, page = conversationPage, pageSize = conversationPageSize) {
    const request = ++conversationListRequest.current;
    if (!nextAccountId.trim()) return;
    try {
      const payload = await api.conversations(nextAccountId, pageSize, (page - 1) * pageSize);
      if (request !== conversationListRequest.current) return;
      setConversations(payload.conversations ?? []);
      setConversationPage(page);
      setConversationTotal(payload.total ?? 0);
    } catch (error) {
      if (request !== conversationListRequest.current) return;
      showNotice(error instanceof Error ? error.message : "历史会话加载失败");
    }
  }

  async function openConversation(id: string) {
    if (!accountId.trim()) return;
    resetConversation();
    const scope = conversationScope.current;
    setIsOpening(true);
    try {
      const payload = await api.conversation(id, accountId);
      if (scope !== conversationScope.current) return;
      setConversationId(payload.id);
      setMessages(
        payload.messages?.length
          ? payload.messages
          : [{ role: "system", content: "这条历史会话没有可展示的消息。" }]
      );
      setActiveView("desk");
      showNotice("历史会话已载入");
      const insights = collectInsights(payload.messages ?? []);
      setExecutionRecords(insights.executions);
      setResultCards(insights.results.map(card => card.refundId ? { ...card, status: "checking" } : card));
      void loadHistoricalTools(id, accountId, scope, insights.executions);
      void refreshHistoricalRefunds(insights.results, accountId, scope);
    } catch (error) {
      if (scope !== conversationScope.current) return;
      showNotice(error instanceof Error ? error.message : "会话载入失败");
    } finally {
      if (scope === conversationScope.current) setIsOpening(false);
    }
  }

  async function loadHistoricalTools(id: string, account: string, scope: number, previous: ExecutionRecord[]) {
    try {
      const payload = await api.toolCalls(id, account);
      if (scope !== conversationScope.current) return;
      const records = (payload.tool_calls ?? []).map((item, index) => ({
        id: String(item.id ?? index),
        action: "历史工具调用",
        tool: FUNCTION_LABELS.get(item.tool_name ?? "") || item.tool_name || "未命名工具",
        input: item.input_json,
        output: item.output_json
      }));
      if (records.length) setExecutionRecords(current => current === previous ? records : current);
    } catch (error) {
      if (scope === conversationScope.current) {
        showNotice(error instanceof Error ? error.message : "历史工具调用加载失败");
      }
    }
  }

  async function refreshHistoricalRefunds(cards: ResultCard[], account: string, scope: number) {
    const ids = new Set(cards.flatMap(card => card.refundId ? [card.refundId] : []));
    await Promise.all(Array.from(ids, async id => {
      const record = await api.refundDetail(id, account).catch(() => null);
      if (scope !== conversationScope.current) return;
      setResultCards(current => current.map(card => {
        if (card.refundId !== id || card.status !== "checking") return card;
        return record?.status ? updateRefundResult(card, record) : { ...card, status: "unavailable" };
      }));
    }));
  }

  async function loadQualityHistory() {
    const scope = conversationScope.current;
    const request = ++qualityHistoryRequest.current;
    const isCurrent = () => scope === conversationScope.current && request === qualityHistoryRequest.current;
    try {
      const [reviews, candidates] = await Promise.all([
        api.qualityReviews(accountId, conversationId),
        api.faqCandidates(accountId, { candidateId: focusedFaqId })
      ]);
      if (!isCurrent()) return;
      setQualityReviews(reviews.reviews ?? []);
      setFaqCandidates(candidates.candidates ?? []);
      setCanReviewFaq(candidates.can_review === true);
    } catch (error) {
      if (!isCurrent()) return;
      showNotice(error instanceof Error ? error.message : "复盘记录加载失败");
    }
  }

  function switchScenario(scenario: ScenarioPreset) {
    setActiveScenarioId(scenario.id);
    setSelectedFunctions(new Set(scenario.functions));
  }

  function toggleFunction(key: string) {
    setSelectedFunctions((current) => {
      const next = new Set(current);
      if (next.has(key)) {
        next.delete(key);
      } else {
        next.add(key);
      }
      return next;
    });
  }

  function toggleProduct(name: string) {
    setSelectedProducts((current) => {
      const next = new Set(current);
      if (next.has(name)) {
        next.delete(name);
      } else {
        next.add(name);
      }
      return next;
    });
  }

  async function handleSend(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const content = draft.trim();
    if (!content || !accountId.trim() || isSending || isOpening) {
      return;
    }

    const scope = conversationScope.current;
    const controller = new AbortController();
    streamRequest.current = controller;
    streamDraft.current = "";
    setStreamText("");
    setStreamStopped(null);
    const userMessage: ChatMessage = { role: "user", content };
    const history = messages.filter((item) => item.role !== "system");
    setMessages((current) => [...current, userMessage]);
    setDraft("");
    setIsSending(true);

    function flushStream() {
      streamFrame.current = null;
      if (scope === conversationScope.current) setStreamText(streamDraft.current);
    }
    function queueDelta(text: string) {
      if (scope !== conversationScope.current) return;
      streamDraft.current += text;
      if (streamFrame.current === null) streamFrame.current = requestAnimationFrame(flushStream);
    }

    let response: ChatResponse | undefined;
    try {
      response = await api.chat({
        message: content,
        accountId,
        conversationId,
        supportFunctions: selectedFunctionKeys,
        productList: selectedProductNames,
        history,
        signal: controller.signal,
        onDelta: queueDelta
      });
      if (scope !== conversationScope.current) return;
      setStreamText("");
    } catch (error) {
      if (scope !== conversationScope.current) return;
      setStreamText(streamDraft.current);
      const reason = error instanceof Error ? error.message : "回复中断，请核对会话记录。";
      setStreamStopped(streamDraft.current ? `${reason}（已保留收到的内容）` : reason);
    } finally {
      if (streamRequest.current === controller) {
        streamRequest.current = null;
        if (streamFrame.current !== null) cancelAnimationFrame(streamFrame.current);
        streamFrame.current = null;
        setIsSending(false);
      }
    }

    if (!response || scope !== conversationScope.current) return;
    const answer = response.answer || streamDraft.current || "后端没有返回内容。";
    setMessages((current) => [
      ...current,
      {
        role: "assistant",
        content: answer,
        metadata: { ...response.metadata, bot_usage: response.bot_usage, conversation_id: response.conversation_id }
      }
    ]);
    setConversationId(response.conversation_id ?? conversationId);
    const insights = botUsageToInsights(response.bot_usage);
    setExecutionRecords(insights.executions);
    setResultCards(insights.results);
    void loadConversations(accountId);
  }

  async function handleSummary() {
    const scope = conversationScope.current;
    try {
      const summaryMessages = messages.filter(
        (item) => item.role === "user" || item.role === "assistant"
      );
      if (
        !summaryMessages.some((item) => item.role === "user") ||
        !summaryMessages.some((item) => item.role === "assistant")
      ) {
        setSummary("请先完成一轮客户提问和客服回复，再生成会话总结。");
        return;
      }
      setSummary("正在生成会话总结...");
      const payload = await api.summary(summaryMessages);
      if (scope !== conversationScope.current) return;
      setSummary(payload.summary || "暂无可总结内容。");
    } catch (error) {
      if (scope !== conversationScope.current) return;
      setSummary(`生成失败：${error instanceof Error ? error.message : "未知错误"}`);
    }
  }

  async function handleQuality() {
    const scope = conversationScope.current;
    try {
      setQuality("正在检查当前会话的完整对话...");
      const content = messages
        .filter((item) => item.role === "user" || item.role === "assistant")
        .map((item) => `${item.role}: ${item.content}`)
        .join("\n");
      const payload = await api.quality(
        content,
        qualityKeywords,
        conversationId,
        accountId
      );
      if (scope !== conversationScope.current) return;
      const structured = payload.structured_result;
      const prefix = structured
        ? `风险等级：${structured.risk_level ?? "unknown"}，命中 ${structured.hit_count ?? 0} 条\n`
        : "";
      setQuality(`${prefix}${payload.result || "没有返回质检说明。"}`);
    } catch (error) {
      if (scope !== conversationScope.current) return;
      setQuality(`质检失败：${error instanceof Error ? error.message : "未知错误"}`);
    }
  }

  async function handleSaveFaq() {
    const scope = conversationScope.current;
    try {
      const question = latestUserMessage?.content;
      const answer = latestAssistantMessage?.content;
      if (!question || !answer) {
        setFaqResult("需要至少一轮客户问题和助手回复后才能沉淀 FAQ。");
        return;
      }
      setFaqResult("正在保存 FAQ...");
      const payload = await api.saveFaq({
        question,
        answer,
        score: faqScore,
        accountId,
        conversationId
      });
      if (scope !== conversationScope.current) return;
      setFaqResult("FAQ 候选已提交，等待审核。");
      if (payload.candidate) {
        const candidate = payload.candidate;
        setFaqCandidates(current => [candidate, ...current.filter(item => item.id !== candidate.id)]);
      }
      void loadQualityHistory();
    } catch (error) {
      if (scope !== conversationScope.current) return;
      setFaqResult(`保存失败：${error instanceof Error ? error.message : "未知错误"}`);
    }
  }

  async function handleFaqReview(id: number, review: FAQReview) {
    const scope = conversationScope.current;
    const candidate = await api.reviewFaq(accountId, id, review);
    if (scope !== conversationScope.current) return;
    setFaqCandidates(current => current.map(item => item.id === id ? candidate : item));
  }

  async function handleRefundAction(
    refundId: string,
    action: RefundAction
  ) {
    const scope = conversationScope.current;
    try {
      const payload = await api.refundAction(refundId, action, accountId);
      if (scope !== conversationScope.current) return;
      setResultCards(current => current.map(card => card.refundId === refundId ? updateRefundResult(card, payload) : card));
      showNotice(payload.message || "退款状态已更新");
    } catch (error) {
      if (scope !== conversationScope.current) return;
      showNotice(error instanceof Error ? error.message : "退款操作失败");
    }
  }

  function resetConversation() {
    conversationScope.current++;
    streamRequest.current?.abort();
    streamRequest.current = null;
    if (streamFrame.current !== null) cancelAnimationFrame(streamFrame.current);
    streamFrame.current = null;
    streamDraft.current = "";
    setStreamText("");
    setStreamStopped(null);
    setConversationId(null);
    setMessages([]);
    setDraft("");
    setIsSending(false);
    setIsOpening(false);
    setExecutionRecords([]);
    setResultCards([]);
    setSummary("暂无会话总结。");
    setQuality("暂无质检记录。");
    setFaqResult("暂无 FAQ 沉淀。");
  }

  function startNewConversation() {
    resetConversation();
    setActiveView("desk");
  }

  function clearAccountViews() {
    resetConversation();
    setConversations([]);
    setConversationPage(1);
    setConversationTotal(0);
    setQualityReviews([]);
    clearFaqFocus();
    setNotice(null);
  }

  function switchAccount(nextAccount: string) {
    clearAccountViews();
    setAccountId(nextAccount);
    void loadConversations(nextAccount, 1, conversationPageSize);
  }

  function clearFaqFocus() {
    setFocusedFaqId(undefined);
    setFaqCandidates([]);
    setCanReviewFaq(false);
  }

  function openFaqFromAfterSales(candidate: PendingFaq) {
    if (candidate.account_id !== accountId) switchAccount(candidate.account_id);
    else clearFaqFocus();
    setFocusedFaqId(candidate.id);
    setActiveView("quality");
  }

  function showNotice(message: string) {
    setNotice(message);
    window.setTimeout(() => setNotice(null), 2600);
  }

  return (
    <div className="app">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark"><Headphones size={21} strokeWidth={1.8} /></div>
          <div>
            <strong>客服中控台</strong>
            <small className="staff-name" title={staff.id}>{staff.id} · {staff.can_manage ? "管理员" : staff.can_approve_refunds || staff.can_review_faq ? "主管" : "客服"}</small>
          </div>
        </div>

        <nav className="nav" aria-label="主导航">
          {viewItems.filter(item => staff.can_manage || (item.id !== "management" && item.id !== "settings")).map((item) => {
            const Icon = item.icon;
            return (
              <button
                key={item.id}
                data-view={item.id}
                aria-current={activeView === item.id ? "page" : undefined}
                className={activeView === item.id ? "nav-item is-active" : "nav-item"}
                onClick={() => {
                  if (item.id === "quality" && focusedFaqId !== undefined) clearFaqFocus();
                  setActiveView(item.id);
                }}
                type="button"
              >
                <Icon size={18} strokeWidth={1.7} />
                <span>{item.label}</span>
              </button>
            );
          })}
        </nav>

        {activeView === "desk" && (
          <section className="conversation-rail" aria-labelledby="desk-recent-heading">
            <h2 id="desk-recent-heading">最近会话</h2>
            <ConversationList items={conversations} activeId={conversationId} onOpen={openConversation} />
          </section>
        )}

        <div className="sidebar-foot">
          <span className={`status-dot is-${health}`}>{healthLabel}</span>
          <button className="icon-btn" onClick={onPassword} aria-label="修改密码" title={staff.id + " · 修改密码"} type="button"><CircleUserRound size={18} /></button>
          <button className="icon-btn" onClick={onLogout} aria-label="退出登录" title="退出登录" type="button"><LogOut size={17} /></button>
          <button className="icon-btn" onClick={refreshHealth} title="刷新服务状态" type="button">
            <RotateCcw size={15} />
          </button>
        </div>
      </aside>

      <main className="workspace">
        <header className="page-header">
          <div className="page-title">
            <h1>{activeViewItem.title}</h1>
            {activeView !== "desk" && <p>{activeViewItem.subtitle}</p>}
          </div>
          <div className="page-actions">
            {activeView === "support" ? (
              <a className="btn" href="/customer" target="_blank" rel="noopener noreferrer">打开客户入口</a>
            ) : activeView !== "settings" && activeView !== "management" && activeView !== "after-sales" && <>
            <label className="account-field" title="客户账号">
              <span>账号</span>
              <input
                aria-label="客户账号"
                onChange={(event) => switchAccount(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") void loadConversations(accountId, 1, conversationPageSize);
                }}
                value={accountId}
              />
              <button
                className="icon-btn"
                onClick={() => loadConversations(accountId, 1, conversationPageSize)}
                title="按账号刷新会话"
                type="button"
              >
                <RotateCcw size={14} />
              </button>
            </label>
            <button className="btn new-reception" onClick={startNewConversation} title="新接待" type="button">
              <Plus size={16} />
              <span className="btn-text">新接待</span>
            </button>
            </>}
            {activeView === "desk" && (
              <button
                aria-pressed={contextOpen}
                className={contextOpen ? "btn is-active" : "btn"}
                onClick={() => setContextOpen((current) => !current)}
                title={contextOpen ? "收起上下文面板" : "展开上下文面板"}
                type="button"
              >
                <PanelRight size={16} />
                <span className="btn-text">工作面板</span>
                {resultCards.length > 0 && <span className="badge accent">{resultCards.length}</span>}
              </button>
            )}
          </div>
        </header>

        <div className={activeView === "desk" ? "page-body is-desk" : "page-body"}>
          {activeView === "desk" && (
            <DeskView
              activeScenario={activeScenario}
              contextOpen={contextOpen}
              conversationId={conversationId}
              conversations={conversations}
              draft={draft}
              executionRecords={executionRecords}
              isSending={isSending}
              isOpening={isOpening}
              messages={messages}
              products={products}
              resultCards={resultCards}
              selectedFunctions={selectedFunctions}
              selectedProducts={selectedProducts}
              streamStopped={streamStopped}
              streamText={streamText}
              onCloseContext={() => setContextOpen(false)}
              onDraftChange={setDraft}
              onOpenConversation={(id) => {
                if (!isWide) setContextOpen(false);
                void openConversation(id);
              }}
              onPrompt={(prompt) => setDraft(prompt)}
              onScenario={switchScenario}
              onSend={handleSend}
              onToggleFunction={toggleFunction}
              onToggleProduct={toggleProduct}
              onRefundAction={handleRefundAction}
            />
          )}

          {activeView === "history" && (
            <HistoryView
              accountId={accountId}
              conversationId={conversationId}
              conversations={conversations}
              onOpenConversation={openConversation}
              onRefresh={() => loadConversations(accountId, conversationPage, conversationPageSize)}
              page={conversationPage}
              pageSize={conversationPageSize}
              total={conversationTotal}
              onPage={(page) => loadConversations(accountId, page, conversationPageSize)}
              onPageSize={(pageSize) => loadConversations(accountId, 1, pageSize)}
            />
          )}

          {activeView === "support" && <SupportQueueView />}
          {activeView === "after-sales" && <AfterSalesView onReviewFaq={openFaqFromAfterSales} />}

          {activeView === "products" && (
            <ProductsView
              products={products}
              selectedProducts={selectedProducts}
              selectedFunctions={selectedFunctions}
              onToggleFunction={toggleFunction}
              onToggleProduct={toggleProduct}
            />
          )}

          {activeView === "quality" && (
            <QualityView
              faqResult={faqResult}
              faqScore={faqScore}
              quality={quality}
              qualityKeywords={qualityKeywords}
              summary={summary}
              onFaqScore={setFaqScore}
              onKeywords={setQualityKeywords}
              onQuality={handleQuality}
              onSaveFaq={handleSaveFaq}
              canReviewFaq={canReviewFaq}
              onReviewFaq={handleFaqReview}
              onSummary={handleSummary}
              qualityReviews={qualityReviews}
              faqCandidates={faqCandidates}
              focusedFaqId={focusedFaqId}
              onShowAllFaq={clearFaqFocus}
            />
          )}

          {staff.can_manage && activeView === "management" && <AdminManagementView onProductsImported={() => void loadProducts(true)} />}
          {activeView === "operations" && <OperationsView key={accountId} accountId={accountId} />}

          {staff.can_manage && activeView === "settings" && <SettingsView onModelChange={showNotice} />}
        </div>
      </main>

      {notice && <div className="toast" role="status">{notice}</div>}
    </div>
  );
}
