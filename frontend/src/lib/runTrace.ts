export const runStageLabels: Record<string, string> = {
  memory: "会话记忆",
  retrieval: "知识检索",
  model: "模型调用",
  order_check: "订单查询",
  pack_track: "物流查询",
  package_track: "包裹查询",
  order_refund: "退款申请",
  tool: "业务工具",
  mock: "模拟回复"
};

export const runStatusLabels: Record<string, string> = {
  ok: "执行成功",
  empty: "空回复",
  error: "执行失败",
  interrupted: "执行中断",
  unknown: "结果未知"
};

export const runSendHints: Record<string, string> = {
  ok: "执行已完成；是否已发送以对话记录为准。",
  empty: "未生成可发送回复。",
  error: "执行失败，回复可能未发送。",
  interrupted: "执行中断，回复可能未完整发送。",
  unknown: "执行结果未知，无法确认是否发送。"
};

export function runStatusTone(status: string): string {
  if (status === "ok") return "run-ok";
  if (status === "error") return "run-fail";
  if (status === "interrupted" || status === "empty") return "run-warn";
  return "run-idle";
}

export const ms = (value: number | null | undefined) => value == null ? "—" : `${value} ms`;

export const money = (value: number | null | undefined) =>
  value == null ? "未计价" : "¥" + Number(value).toLocaleString("zh-CN", { maximumFractionDigits: 8 });

export const tokens = (value: number | null | undefined) =>
  value == null ? "—" : value.toLocaleString("zh-CN");

export const stageWidth = (duration: number, total: number) =>
  Math.min(100, duration / Math.max(1, total) * 100) + "%";

export const runTime = (createdAt: number) => new Date(createdAt * 1000).toLocaleString("zh-CN");

export const runDateTime = (createdAt: number) => new Date(createdAt * 1000).toISOString();
