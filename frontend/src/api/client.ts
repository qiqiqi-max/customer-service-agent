import type {
  ChatMessage,
  ConversationDetail,
  ConversationsResponse,
  FAQCandidateRecord,
  FAQResponse,
  FAQReview,
  HealthResponse,
  ProductListResponse,
  QualityReviewRecord,
  QualityResponse,
  RefundAction,
  RefundRecord,
  SummaryResponse,
  ToolCallRecord
} from "../types";
import { staffSession } from "./credentials";
import { readChat } from "./chatStream";
import type { LoginResult, Staff } from "./credentials";
import type { ModelConnection, ModelProviderCatalog, ModelTestResult } from "./modelConnection";

type RequestOptions = {
  method?: "GET" | "POST" | "PATCH" | "PUT" | "DELETE";
  body?: unknown;
  signal?: AbortSignal;
  cache?: RequestCache;
  customerKey?: string;
  modelConnection?: ModelConnection;
};

export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
    this.name = "ApiError";
  }
}

async function fetchResponse(path: string, options: RequestOptions): Promise<Response> {
  const headers: Record<string, string> = {};
  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
  }
  const session = options.customerKey === undefined && path !== "/api/auth/login" ? staffSession() : "";
  if (options.customerKey !== undefined) headers["X-Customer-Key"] = options.customerKey;
  else if (session) headers["X-Staff-Session"] = session;
  const connection = options.modelConnection;
  if (connection) {
    headers["X-LLM-Provider"] = connection.provider;
    headers["X-LLM-Model"] = connection.model;
    headers["X-LLM-API-Key"] = connection.apiKey;
    if (connection.provider === "custom" && connection.baseUrl) {
      headers["X-LLM-Base-URL"] = connection.baseUrl;
    }
  }
  const response = await fetch(path, {
    method: options.method ?? "GET",
    headers,
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
    signal: options.signal,
    cache: options.cache
  });

  if (!response.ok) {
    const payload = safeJson(await response.text());
    if (response.status === 401 && session && session === staffSession()) {
      window.dispatchEvent(new Event("csa:expired"));
    }
    throw new ApiError(extractError(payload, response.status, options.customerKey !== undefined), response.status);
  }

  return response;
}

export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const response = await fetchResponse(path, options);
  const text = await response.text();
  return (text ? safeJson(text) : {}) as T;
}

function safeJson(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return { message: text };
  }
}

function extractError(payload: unknown, status: number, customer: boolean): string {
  const code = errorCode(payload);
  if (status === 401) {
    if (customer) return "客户访问密钥缺失或无效。";
    if (payload && typeof payload === "object" && "detail" in payload && typeof payload.detail === "string") return payload.detail;
    return "登录已失效，请重新登录。";
  }
  if (status === 403 && code === "RefundApproverRequired") {
    return "当前账号没有退款审批权限。";
  }
  if (payload && typeof payload === "object") {
    const detail = "detail" in payload ? (payload as { detail?: unknown }).detail : undefined;
    if (detail && typeof detail === "object" && "message" in detail) {
      return String((detail as { message?: unknown }).message);
    }
    if (typeof detail === "string") {
      return detail;
    }
    if ("message" in payload) {
      return String((payload as { message?: unknown }).message);
    }
  }
  return `请求失败，状态码 ${status}`;
}

function errorCode(payload: unknown): string | undefined {
  if (!payload || typeof payload !== "object" || !("detail" in payload)) {
    return undefined;
  }
  const detail = (payload as { detail?: unknown }).detail;
  if (detail && typeof detail === "object" && "code" in detail) {
    return String((detail as { code?: unknown }).code);
  }
  return undefined;
}

export const api = {
  login: (username: string, password: string) =>
    request<LoginResult>("/api/auth/login", { method: "POST", body: { username, password } }),
  me: () => request<Staff>("/api/auth/me", { cache: "no-store" }),
  logout: () => request("/api/auth/logout", { method: "POST" }),
  changePassword: (current_password: string, new_password: string) =>
    request<LoginResult>("/api/auth/password", { method: "POST", body: { current_password, new_password } }),
  saveModel: (connection: ModelConnection) =>
    request("/api/llm/config", { method: "PUT", modelConnection: connection }),
  restoreModel: () => request("/api/llm/config", { method: "DELETE" }),
  modelProviders: () => request<ModelProviderCatalog>("/api/llm/providers"),
  testModel: (connection: ModelConnection | undefined, signal?: AbortSignal) =>
    request<ModelTestResult>("/api/llm/test", { method: "POST", modelConnection: connection, signal }),
  health: () => request<HealthResponse>("/health"),
  ready: () => request<HealthResponse>("/ready"),
  products: () => request<ProductListResponse>("/api/products"),
  conversations: (accountId: string, limit = 20, offset = 0) =>
    request<ConversationsResponse>(
      `/api/conversations?limit=${limit}&offset=${offset}&account_id=${encodeURIComponent(accountId)}`
    ),
  conversation: (conversationId: string, accountId: string) =>
    request<ConversationDetail>(
      `/api/conversations/${encodeURIComponent(conversationId)}?account_id=${encodeURIComponent(
        accountId
      )}`
    ),
  toolCalls: (conversationId: string, accountId: string, limit = 100) =>
    request<{ conversation_id: string; tool_calls: ToolCallRecord[] }>(
      `/api/conversations/${encodeURIComponent(
        conversationId
      )}/tool-calls?account_id=${encodeURIComponent(accountId)}&limit=${limit}`
    ),
  qualityReviews: (accountId: string, conversationId?: string | null, limit = 50) =>
    request<{ reviews: QualityReviewRecord[]; total?: number }>(
      `/api/quality-reviews?account_id=${encodeURIComponent(accountId)}${conversationId ? `&conversation_id=${encodeURIComponent(conversationId)}` : ""}&limit=${limit}`
    ),
  faqCandidates: (accountId: string, { limit = 50, candidateId }: { limit?: number; candidateId?: number } = {}) =>
    request<{ candidates: FAQCandidateRecord[]; can_review: boolean }>(
      `/api/faq-candidates?account_id=${encodeURIComponent(accountId)}&limit=${limit}${candidateId === undefined ? "" : `&candidate_id=${candidateId}`}`
    ),
  reviewFaq: (accountId: string, candidateId: number, review: FAQReview) =>
    request<FAQCandidateRecord>(`/api/faq-candidates/${candidateId}/review`, {
      method: "POST", body: { ...review, account_id: accountId }
    }),
  chat: async (input: {
    message: string;
    accountId: string;
    conversationId?: string | null;
    supportFunctions: string[];
    productList: string[];
    history: ChatMessage[];
    signal: AbortSignal;
    onDelta: (text: string) => void;
  }) => {
    const response = await fetchResponse("/api/chat", {
      method: "POST",
      signal: input.signal,
      body: {
        stream: true,
        message: input.message,
        account_id: input.accountId,
        conversation_id: input.conversationId || undefined,
        support_functions: input.supportFunctions,
        product_list: input.productList,
        history: input.history,
        model: "customer-service-agent"
      }
    });
    return readChat(response, input.onDelta);
  },
  summary: (messages: ChatMessage[]) =>
    request<SummaryResponse>("/api/summary", {
      method: "POST",
      body: {
        messages,
        model: "customer-service-agent"
      }
    }),
  quality: (
    content: string,
    keywords: string,
    conversationId?: string | null,
    accountId?: string
  ) =>
    request<QualityResponse>("/api/quality-check", {
      method: "POST",
      body: {
        content,
        keywords,
        account_id: accountId || "100000",
        conversation_id: conversationId || undefined,
        model: "customer-service-agent"
      }
    }),
  saveFaq: (input: {
    question: string;
    answer: string;
    score: number;
    accountId: string;
    conversationId?: string | null;
  }) =>
    request<FAQResponse>("/api/faqs", {
      method: "POST",
      body: {
        question: input.question.slice(0, 100),
        answer: input.answer.slice(0, 500),
        score: input.score,
        account_id: input.accountId,
        conversation_id: input.conversationId || undefined
      }
    }),
  refundDetail: (refundId: string, accountId: string) =>
    request<RefundRecord>(`/api/refunds/${encodeURIComponent(refundId)}?account_id=${encodeURIComponent(accountId)}`),
  refundAction: (refundId: string, action: RefundAction, accountId: string) =>
    request<RefundRecord>(`/api/refunds/${encodeURIComponent(refundId)}/${action}`, {
      method: "POST",
      body: { account_id: accountId }
    })
};
