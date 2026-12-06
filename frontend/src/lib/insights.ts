import { FUNCTION_LABELS } from "../data/workbench";
import type { BotUsage, ChatMessage, ExecutionRecord, RefundRecord, ResultCard } from "../types";

export function botUsageToInsights(botUsage?: BotUsage | null): {
  executions: ExecutionRecord[];
  results: ResultCard[];
} {
  const actions = botUsage?.action_details ?? [];
  const executions: ExecutionRecord[] = [];
  const results: ResultCard[] = [];

  actions.forEach((action, actionIndex) => {
    (action.tool_details ?? []).forEach((tool, toolIndex) => {
      const toolName = tool.name || action.name || "tool";
      executions.push({
        id: `${actionIndex}-${toolIndex}-${toolName}`,
        action: action.name || "工具调用",
        tool: FUNCTION_LABELS.get(toolName) || toolName,
        input: tool.input,
        output: tool.output
      });
      results.push(normalizeResult(toolName, tool.output, `${actionIndex}-${toolIndex}`));
    });
  });

  return { executions, results: results.filter(Boolean) };
}

export function collectInsights(messages: ChatMessage[]) {
  return messages.reduce(
    (acc, message, index) => {
      const usage = message.metadata?.bot_usage as BotUsage | undefined;
      const insights = botUsageToInsights(usage);
      acc.executions.push(...insights.executions);
      acc.results.push(...insights.results.map(card => ({ ...card, id: `${index}-${card.id}` })));
      return acc;
    },
    { executions: [] as ExecutionRecord[], results: [] as ResultCard[] }
  );
}

export function normalizeResult(toolName: string, output: unknown, id: string): ResultCard {
  const value = Array.isArray(output) ? output[0] : output;
  const refund = toolName === "order_refund" && value && typeof value === "object"
    ? value as RefundRecord
    : undefined;
  const fields =
    value && typeof value === "object"
      ? Object.entries(value as Record<string, unknown>)
          .slice(0, 6)
          .map(([label, fieldValue]) => ({ label, value: formatValue(fieldValue) }))
      : [{ label: "结果", value: formatValue(output) }];

  return {
    id: `${toolName}-${id}`,
    type: FUNCTION_LABELS.get(toolName) || toolName,
    title: inferTitle(toolName, value),
    status: refund?.status,
    refundId: refund?.refund_id || refund?.id,
    fields,
    raw: output
  };
}

export function updateRefundResult(card: ResultCard, record: RefundRecord): ResultCard {
  return {
    ...normalizeResult("order_refund", record, card.id),
    id: card.id,
    refundId: card.refundId
  };
}

function inferTitle(toolName: string, value: unknown) {
  if (value && typeof value === "object") {
    const item = value as Record<string, unknown>;
    return String(item.product_name || item.order_id || item.document_name || item.title || toolName);
  }
  return FUNCTION_LABELS.get(toolName) || toolName;
}

export function formatValue(value: unknown): string {
  if (value === null || value === undefined) {
    return "暂无";
  }
  if (typeof value === "string") {
    return value;
  }
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  return JSON.stringify(value, null, 2);
}

export function formatTime(value?: string | number) {
  if (value === undefined || value === null || value === "") {
    return "暂无时间";
  }
  // The API returns epoch seconds; Date expects milliseconds.
  const date = new Date(typeof value === "number" ? value * 1000 : value);
  if (Number.isNaN(date.getTime())) {
    return String(value);
  }
  return date.toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit"
  });
}
