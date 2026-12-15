import { mockSession, manager } from "./staff";
import { expect, test } from "@playwright/test";

const refund = { refund_id: "refund-1", order_id: "order-1", status: "pending_approval" };
const refundUsage = {
  action_details: [{ name: "业务工具", tool_details: [{ name: "order_refund", output: refund }] }]
};

test.beforeEach(async ({ page }) => {
  await page.route(url => url.pathname.startsWith("/api/"), route => route.abort());
  await mockSession(page);
  await page.route("**/health", route => route.fulfill({ json: { status: "ok" } }));
  await page.route("**/api/products", route => route.fulfill({ json: { products: [] } }));
  await page.route("**/api/conversations?*", route => {
    const account = new URL(route.request().url()).searchParams.get("account_id");
    return route.fulfill({ json: {
      conversations: account === "100000" ? [{ id: "conv-1", title: "退款记录", account_id: account }] : [],
      total: account === "100000" ? 1 : 0
    } });
  });
  await page.route("**/api/conversations/conv-1?*", route => route.fulfill({ json: {
    id: "conv-1",
    messages: [
      { role: "user", content: "申请退款" },
      { role: "assistant", content: "已提交申请", metadata: { bot_usage: refundUsage } }
    ]
  } }));
  await page.route("**/api/conversations/*/tool-calls?*", route => route.fulfill({ json: { tool_calls: [] } }));
});

test("a pending chat cannot update the new customer's conversation", async ({ page }) => {
  let releaseReply!: () => void;
  const reply = new Promise<void>(resolve => { releaseReply = resolve; });
  await page.route("**/api/chat", async route => {
    await reply;
    await route.fulfill({ json: { answer: "过期回复", conversation_id: "old-conversation" } });
  });

  await page.goto("/");
  const composer = page.getByPlaceholder("输入客户消息…");
  await composer.fill("旧客户问题");
  const sent = page.waitForRequest("**/api/chat");
  await page.getByRole("button", { name: "发送", exact: true }).click();
  const chatRequest = await sent;
  const aborted = page.waitForEvent("requestfailed", req => req === chatRequest);
  await page.getByRole("textbox", { name: "客户账号" }).fill("200000");
  releaseReply();
  const failedRequest = await aborted;
  expect(failedRequest.failure()?.errorText).toContain("ERR_ABORTED");
  await expect(page.getByRole("button", { name: "发送", exact: true })).toBeVisible();
  await expect(page.getByText("旧客户问题", { exact: true })).toHaveCount(0);
  await expect(page.getByText("过期回复", { exact: true })).toHaveCount(0);
  await expect(page.getByText("新会话，发送后归档")).toBeVisible();
});

test("a reopened refund reflects the server status and available action", async ({ page }) => {
  let status = "approved";
  await page.route("**/api/refunds/refund-1?*", route => route.fulfill({ json: { ...refund, status } }));
  await page.route("**/api/refunds/refund-1/execute", route => {
    expect(route.request().postDataJSON().account_id).toBe("100000");
    status = "executed";
    return route.fulfill({ json: { ...refund, status } });
  });
  await page.goto("/");
  await page.getByRole("navigation").getByRole("button", { name: "历史会话" }).click();
  await page.getByRole("row", { name: /退款记录/ }).click();
  await page.getByRole("tab", { name: /结果/ }).click();
  await expect(page.getByText("已批准，待执行", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "执行退款" }).click();
  await expect(page.getByText("退款已完成", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "执行退款" })).toHaveCount(0);
});

test("a reviewer can edit a redacted FAQ candidate and publish it", async ({ page }) => {
  let candidate = {
    id: 7, question: "怎样查物流？", answer: "通过 [已脱敏] 查询。", status: "pending_review"
  };
  await page.route("**/api/quality-reviews?*", route => route.fulfill({ json: { reviews: [] } }));
  await page.route("**/api/faq-candidates?*", route => route.fulfill({ json: {
    candidates: [candidate], can_review: true
  } }));
  await page.route("**/api/faq-candidates/7/review", route => {
    const data = route.request().postDataJSON();
    expect(data).toEqual({
      account_id: "100000", action: "publish", question: "怎样查物流？", answer: "在订单详情查看物流。"
    });
    candidate = { ...candidate, answer: data.answer, status: "published" };
    return route.fulfill({ json: candidate });
  });
  await page.goto("/");
  await page.getByRole("button", { name: "质检复盘" }).click();
  await page.getByRole("button", { name: "审核" }).click();
  await page.getByRole("textbox", { name: "答案" }).fill("在订单详情查看物流。");
  await page.getByRole("button", { name: "批准并发布" }).click();
  await expect(page.getByText("已发布", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "审核" })).toHaveCount(0);
});

test("changing staff credentials clears prior customer data and pending replies", async ({ page }) => {
  let releaseReply!: () => void;
  const reply = new Promise<void>(resolve => { releaseReply = resolve; });
  await page.route("**/api/conversations?*", route => {
    if (route.request().headers()["x-staff-session"] === "next-staff-key") {
      return route.fulfill({ status: 403, json: { detail: "AccountAccessDenied" } });
    }
    return route.fallback();
  });
  await page.route("**/api/chat", async route => {
    await reply;
    await route.fulfill({ json: { answer: "上一位客服的回复", conversation_id: "prior-staff" } });
  });
  await page.goto("/");
  await expect(page.getByRole("button", { name: /退款记录/ })).toBeVisible();
  await page.getByPlaceholder("输入客户消息…").fill("原接待消息");
  const sent = page.waitForRequest("**/api/chat");
  await page.getByRole("button", { name: "发送", exact: true }).click();
  const chatRequest = await sent;
  const aborted = page.waitForEvent("requestfailed", req => req === chatRequest);

  await page.route("**/api/auth/logout", route => route.fulfill({ json: { ok: true } }));
  await page.route("**/api/auth/login", route => route.fulfill({ json: { token: "next-staff-key", staff: manager } }));
  await page.getByRole("button", { name: "退出登录" }).click();
  await page.getByLabel("员工账号").fill("second");
  await page.getByLabel("密码", { exact: true }).fill("second-password");
  const denied = page.waitForResponse(response => response.url().includes("/api/conversations?") && response.status() === 403);
  await page.getByRole("button", { name: "登录", exact: true }).click();
  await denied;
  releaseReply();
  const failedRequest = await aborted;
  expect(failedRequest.failure()?.errorText).toContain("ERR_ABORTED");
  await page.getByRole("button", { name: "客户接待", exact: true }).click();
  await expect(page.getByText("原接待消息", { exact: true })).toHaveCount(0);
  await expect(page.getByText("上一位客服的回复", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: /退款记录/ })).toHaveCount(0);
});

test("an outstanding refund lookup does not block replying in the reopened conversation", async ({ page }) => {
  let releaseDetails!: () => void;
  const details = new Promise<void>(resolve => { releaseDetails = resolve; });
  await page.route("**/api/refunds/refund-1?*", async route => {
    await details;
    await route.fulfill({ json: { ...refund, status: "approved" } });
  });
  await page.route("**/api/chat", route => {
    expect(route.request().postDataJSON().conversation_id).toBe("conv-1");
    return route.fulfill({ json: { answer: "继续处理售后", conversation_id: "conv-1" } });
  });
  await page.goto("/");
  await page.getByRole("navigation").getByRole("button", { name: "历史会话" }).click();
  const lookupStarted = page.waitForRequest("**/api/refunds/refund-1?*");
  await page.getByRole("row", { name: /退款记录/ }).click();
  await lookupStarted;
  try {
    await page.getByPlaceholder("输入客户消息…").fill("我想补充一个问题");
    await page.getByRole("button", { name: "发送", exact: true }).click();
    await expect(page.getByText("继续处理售后", { exact: true })).toBeVisible();
  } finally {
    releaseDetails();
  }
});

test("narrow desk keeps navigation on one row and inserts editable drafts", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 640 });
  await page.goto("/");
  const nav = page.getByRole("navigation");
  const buttons = nav.getByRole("button");
  await expect(buttons.first()).toBeVisible();
  const rows = await buttons.evaluateAll(items => items.map(item => item.getBoundingClientRect().top));
  expect(new Set(rows).size).toBe(1);
  await expect(page.locator(".prompt-card")).toHaveCount(4);
  const prompt = page.locator('[data-scenario="logistics"]');
  const text = await prompt.locator("span").last().innerText();
  await prompt.click();
  const draft = page.getByLabel("客户消息", { exact: true });
  await expect(draft).toBeFocused();
  await expect(draft).toHaveValue(text);
  await expect(page.locator(".popover-trigger").first()).toContainText("物流咨询");
  await expect(page.locator(".popover-trigger").nth(1)).toContainText("2 项");
  await expect(page.locator(".msg.is-user")).toHaveCount(0);
  await nav.getByRole("button", { name: "接入配置" }).click();
  await expect(page.getByRole("heading", { name: "接入配置", exact: true }).first()).toBeVisible();
});

for (const width of [1440, 390]) {
  test(`workbench layout and keyboard affordances at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.route("**/api/operations?*", route => route.fulfill({ json: {
      trend: [{ date: "2026-12-13", count: 4 }, { date: "2026-12-14", count: 8 }],
      tickets: { total: 12, closed: 8, handoffs: 4, waiting: 1, ratings: 6, average: 4.7 },
      metrics: { runs: 12, success: 11, streamed: 6, p95_ms: 901, first_token_p95_ms: 250,
        tokens: null, priced: 0, metered: 0, cost_cny: null },
      reply_queue: { active: 2, oldest_ready_seconds: 75, failed_last_hour: 3,
        alerts: ["reply_queue_wait", "reply_failures"],
        thresholds: { oldest_ready_seconds: 60, failed_last_hour: 3 } },
      recent: [{ id: 1, conversation_id: "example", created_at: 1797110400, provider: "mock",
        model: "Demo", duration_ms: 645, first_token_ms: 130, status: "ok", stages: [
          { name: "retrieval", duration_ms: 53, hits: 3 }, { name: "mock", duration_ms: 121 }
        ], input_tokens: null, output_tokens: null, cost_cny: null }]
    } }));
    await page.goto("/");
    const navigation = page.getByRole("navigation");
    const active = navigation.locator('[aria-current="page"]');
    await expect(active).toBeVisible();
    await page.keyboard.press("Tab");
    await expect(active).toBeFocused();
    await expect(active).toHaveCSS("outline-style", "solid");
    const headline = page.locator(".draft-sheet h2");
    await expect(headline).toBeVisible();
    await expect(page.locator(".composer textarea")).toBeInViewport();
    const composer = await page.locator(".composer").boundingBox();
    const list = await page.locator(".message-list").boundingBox();
    expect(composer!.y).toBeGreaterThanOrEqual(list!.y + list!.height - 1);
    const bottom = width === 390 ? (await navigation.boundingBox())!.y : page.viewportSize()!.height;
    expect(composer!.y + composer!.height).toBeCloseTo(bottom, 0);
    await page.locator(".composer .popover-trigger").first().click();
    await expect(page.locator(".popover-panel")).toBeInViewport({ ratio: 1 });
    await page.keyboard.press("Escape");
    const fits = () => page.evaluate(() =>
      document.documentElement.scrollWidth <= document.documentElement.clientWidth);
    expect(await fits()).toBe(true);
    if (width === 390) {
      expect((await active.boundingBox())!.height).toBeGreaterThanOrEqual(44);
      expect((await page.locator(".composer button[type=submit]").boundingBox())!.height)
        .toBeGreaterThanOrEqual(44);
    }
    if (width === 390) {
      await page.locator(".page-actions button[aria-pressed]").click();
      await expect(page.locator(".context")).toBeVisible();
    } else {
      await expect(page.locator(".conversation-rail")).toBeVisible();
    }
    await page.getByRole("button", { name: "退款记录", exact: true }).click();
    await expect(page.locator(".msg.is-assistant")).toBeVisible();
    if (width === 390) await expect(page.locator(".context")).not.toBeVisible();
    await expect(page.locator(".toast")).not.toBeVisible();
    await page.screenshot({ path: info.outputPath("mail-workbench.png") });
    await navigation.getByRole("button", { name: "运营看板", exact: true }).click();
    await expect(page.locator(".ops-cards")).toBeVisible();
    await expect(page.getByRole("list", { name: "回复队列提醒" })).toBeVisible();
    await expect(page.getByRole("list", { name: "回复队列提醒" }).getByRole("listitem")).toHaveCount(2);
    await page.screenshot({ path: info.outputPath("mail-operations.png") });
    await page.locator(".run-row summary").scrollIntoViewIfNeeded();
    await expect(page.locator(".run-row summary")).toBeInViewport();
    await page.locator(".run-row summary").click();
    await expect(page.locator(".run-row")).toHaveAttribute("open", "");
    expect(await fits()).toBe(true);
    await page.screenshot({ path: info.outputPath("operations-trace.png") });
  });
}
