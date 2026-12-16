import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { mockSession } from "./staff";

const now = Math.floor(Date.now() / 1000);

const ticketA = {
  id: "runs-a",
  status: "assigned",
  title: "物流进度咨询",
  account_id: "客户 6200",
  assignee_id: "小林",
  order_id: "SF20260600",
  priority: "normal",
  review_pending: 0,
  has_more: false,
  refund_supported: false,
  messages: [
    { id: 5, source: "customer", content: "我的包裹到哪里了？", created_at: now - 900 },
    { id: 6, source: "agent", content: "正在为您查询物流。", created_at: now - 880 },
    { id: 7, source: "customer", content: "明天能送到吗？", created_at: now - 600 },
    { id: 8, source: "agent", content: "预计明天送达。", created_at: now - 580 }
  ]
};

const ticketB = {
  id: "runs-b",
  status: "assigned",
  title: "退货进度咨询",
  account_id: "客户 6201",
  assignee_id: "小林",
  order_id: "SF20260601",
  priority: "normal",
  review_pending: 0,
  has_more: false,
  refund_supported: false,
  messages: [
    { id: 20, source: "customer", content: "退货处理到哪一步了？", created_at: now - 400 },
    { id: 21, source: "agent", content: "正在为您核实退货进度。", created_at: now - 380 }
  ]
};

const latestRun = {
  id: 12,
  created_at: now,
  status: "ok",
  duration_ms: 1200,
  first_token_ms: 240,
  input_tokens: 100,
  output_tokens: 20,
  cost_cny: 0.0012,
  question_id: 7,
  attempt: 1,
  stages: [
    { name: "memory", duration_ms: 20, used: false },
    { name: "retrieval", duration_ms: 40, hits: 3 },
    { name: "model", duration_ms: 900, ok: true },
    { name: "order_check", duration_ms: 60, ok: false }
  ]
};

const mockRun = {
  id: 8,
  created_at: now - 600,
  status: "empty",
  duration_ms: 300,
  first_token_ms: null,
  input_tokens: null,
  output_tokens: null,
  cost_cny: null,
  question_id: 999,
  attempt: null,
  stages: [
    { name: "mock", duration_ms: 120 },
    { name: "internal_payload", duration_ms: 180 }
  ]
};

const olderRun = {
  id: 3,
  created_at: now - 1200,
  status: "interrupted",
  duration_ms: 800,
  first_token_ms: 50,
  input_tokens: 10,
  output_tokens: 0,
  cost_cny: 0,
  question_id: 5,
  attempt: 2,
  stages: [
    { name: "retrieval", duration_ms: 70, hits: 0 },
    { name: "model", duration_ms: 600, ok: false }
  ]
};

async function mockShell(page: Page) {
  await page.route(url => url.pathname.startsWith("/api/"), route => route.abort());
  await mockSession(page);
  await page.route("**/health", route => route.fulfill({ json: { status: "ok" } }));
  await page.route("**/api/products", route => route.fulfill({ json: { products: [] } }));
  await page.route("**/api/conversations?*", route => route.fulfill({ json: { conversations: [], total: 0 } }));
  await page.route("**/api/support/tickets?*", route =>
    route.fulfill({ json: { tickets: [ticketA, ticketB], staff_id: "小林" } }));
  await page.route("**/api/support/tickets/runs-*/messages?*", route => {
    const row = route.request().url().includes("runs-a") ? ticketA : ticketB;
    return route.fulfill({ json: { ...row, messages: row.messages } });
  });
  await page.route("**/api/support/tickets/runs-*/assist", route => {
    const { message_id } = route.request().postDataJSON();
    return route.fulfill({ json: {
      message_id, summary: "客户咨询订单进度。", intent: "订单进度", sentiment: "平静",
      steps: ["核实订单状态"], reply: "您好，我来帮您核实。", cautions: [], source: "local"
    } });
  });
}

async function openTicket(page: Page, title: RegExp) {
  await page.goto("/workbench");
  await page.getByRole("navigation").getByRole("button", { name: "客服待办" }).click();
  await page.getByRole("button", { name: title }).click();
}

test("execution runs are lazy, paginated, refresh cleanly and never fake zero values", async ({ page }) => {
  await mockShell(page);
  const requests: string[] = [];
  await page.route("**/api/support/tickets/runs-a/runs?*", route => {
    const url = new URL(route.request().url());
    requests.push(url.search);
    if (url.searchParams.get("before_id") === "8") {
      return route.fulfill({ json: { items: [olderRun], has_more: false } });
    }
    return route.fulfill({ json: { items: [latestRun, mockRun], has_more: true } });
  });
  let otherRequests = 0;
  await page.route("**/api/support/tickets/runs-b/runs?*", route => {
    otherRequests++;
    return route.fulfill({ json: { items: [], has_more: false } });
  });

  await openTicket(page, /物流进度咨询/);
  const panel = page.getByRole("region", { name: "AI 执行轨迹" });
  const toggle = panel.getByRole("button", { name: /AI 执行轨迹/ });
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  expect(requests).toHaveLength(0);

  await toggle.click();
  await expect(panel.getByText("执行成功")).toBeVisible();
  expect(requests.length).toBeGreaterThan(0);
  expect(requests[0]).toContain("limit=10");
  expect(requests.every(query => query.includes("limit=10") && !query.includes("before_id"))).toBeTruthy();

  const first = panel.locator("details.runs-row").first();
  await first.locator("summary").click();
  await expect(first).toContainText("会话记忆 · 未使用");
  await expect(first).toContainText("知识检索 · 3 条命中");
  await expect(first).toContainText("订单查询 · 失败");
  await expect(first).toContainText("900 ms");
  await expect(first).toContainText("首字 240 ms");
  await expect(first).toContainText("输入 100 · 输出 20 Token");
  await expect(first).toContainText("¥0.0012");
  await first.getByRole("button", { name: "查看提问" }).click();
  await expect(page.locator("#ticket-message-7")).toBeFocused();
  await expect(page.locator("#ticket-message-7")).toHaveClass(/is-target/);

  const second = panel.locator("details.runs-row").nth(1);
  await second.locator("summary").click();
  await expect(second).toContainText("空回复");
  await expect(second).toContainText("模拟模式未调用真实模型");
  await expect(second).toContainText("未生成可发送回复");
  await expect(second).toContainText("首字 —");
  await expect(second).toContainText("输入 — · 输出 — Token");
  await expect(second).toContainText("未计价");
  await expect(second).toContainText("对应提问未加载");
  await expect(second).toContainText("其他阶段");
  await expect(second).not.toContainText("internal_payload");

  await panel.getByRole("button", { name: "加载更早记录" }).click();
  const third = panel.locator("details.runs-row").nth(2);
  await expect(third).toContainText("执行中断");
  expect(requests.at(-1)).toContain("before_id=8");
  await third.locator("summary").click();
  await expect(third).toContainText("输入 10 · 输出 0 Token");
  await expect(third).toContainText("¥0");
  await expect(panel.getByRole("button", { name: "加载更早记录" })).toHaveCount(0);

  const beforeRefresh = requests.length;
  await panel.getByRole("button", { name: "刷新执行轨迹" }).click();
  await expect.poll(() => requests.length).toBeGreaterThan(beforeRefresh);
  expect(requests.at(-1)).not.toContain("before_id");
  await expect(panel.getByText("执行中断")).toHaveCount(0);

  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await panel.scrollIntoViewIfNeeded();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
    expect(await panel.evaluate(el => el.scrollWidth <= el.clientWidth)).toBeTruthy();
  }

  await page.getByRole("button", { name: /退货进度咨询/ }).click();
  const nextPanel = page.getByRole("region", { name: "AI 执行轨迹" });
  const nextToggle = nextPanel.getByRole("button", { name: /AI 执行轨迹/ });
  await expect(nextToggle).toHaveAttribute("aria-expanded", "false");
  await expect(nextPanel.getByText("执行成功")).toHaveCount(0);
  expect(otherRequests).toBe(0);
  await nextToggle.click();
  await expect(nextPanel.getByText("此工单暂无 AI 执行记录。")).toBeVisible();
  expect(otherRequests).toBeGreaterThan(0);
});

test("execution runs cancel on ticket switch and recover from a failed request", async ({ page }) => {
  await mockShell(page);
  await page.route("**/api/support/tickets/runs-a/runs?*", async route => {
    await new Promise(resolve => setTimeout(resolve, 400));
    await route.fulfill({ json: { items: [latestRun], has_more: false } }).catch(() => {});
  });
  let calls = 0;
  let recover = false;
  await page.route("**/api/support/tickets/runs-b/runs?*", route => {
    calls++;
    if (!recover) return route.fulfill({ status: 500, json: { detail: "temporary failure" } });
    return route.fulfill({ json: { items: [{
      id: 21, created_at: now, status: "unknown", duration_ms: 40,
      first_token_ms: null, input_tokens: null, output_tokens: null, cost_cny: null,
      question_id: 20, attempt: null, stages: []
    }], has_more: false } });
  });

  await openTicket(page, /物流进度咨询/);
  const panel = page.getByRole("region", { name: "AI 执行轨迹" });
  await panel.getByRole("button", { name: /AI 执行轨迹/ }).click();
  await page.getByRole("button", { name: /退货进度咨询/ }).click();
  await expect(panel.getByRole("button", { name: /AI 执行轨迹/ })).toHaveAttribute("aria-expanded", "false");
  await page.waitForTimeout(500);
  await expect(panel.getByText("执行成功")).toHaveCount(0);

  await panel.getByRole("button", { name: /AI 执行轨迹/ }).click();
  await expect(panel.getByRole("alert")).toContainText("执行轨迹加载失败");
  recover = true;
  await panel.getByRole("button", { name: "重试", exact: true }).click();
  await expect(panel.getByText("结果未知", { exact: true })).toBeVisible();
  await panel.locator("details.runs-row summary").first().click();
  await expect(panel.getByText("执行结果未知，无法确认是否发送。")).toBeVisible();
  await expect(panel.getByText("未记录执行阶段。")).toBeVisible();
  expect(calls).toBeGreaterThanOrEqual(2);
});
