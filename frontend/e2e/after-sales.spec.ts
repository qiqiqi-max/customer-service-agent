import { mockSession } from "./staff";
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";

const createdAt = 1785956000;
const ticket = {
  id: "ticket-1", account_id: "customer-9", title: "核对重复下单", status: "assigned",
  order_id: "order-9", assignee_id: "staff-1", closed_by: null, handoff_reason: null,
  updated_at: createdAt, messages: []
};
const refund = {
  id: "refund-1", account_id: "customer-9", ticket_id: "ticket-1", order_id: "order-9",
  status: "pending_approval", reason: "客户重复付款", requested_by: "staff-1", approved_by: null,
  rejected_by: null, executed_by: null, failure_reason: null, reviewed_by: null, reviewed_at: null,
  review_note: null, created_at: createdAt, updated_at: createdAt
};
const flags = { can_approve_refunds: true, can_review_faq: true, refund_supported: true };

test.beforeEach(async ({ page }) => {
  await page.route(url => url.pathname.startsWith("/api/"), route => route.abort());
  await mockSession(page, "current-staff-key");
  await page.route("**/health", route => route.fulfill({ json: { status: "ok" } }));
  await page.route("**/api/products", route => route.fulfill({ json: { products: [] } }));
  await page.route("**/api/conversations?*", route => route.fulfill({ json: { conversations: [], total: 0 } }));
  await page.addInitScript(() => {
    sessionStorage.setItem("csa.apiKey", "current-staff-key");
    sessionStorage.setItem("csa.refundApproverKey", "different-legacy-approver-key");
    sessionStorage.setItem("csa.customerKey", "customer-key");
  });
});

test("ticket assistant keeps the draft private until the owner adopts and sends it", async ({ page }) => {
  const calls: { message_id: number; tone: string; draft?: string }[] = [];
  let sent = 0;
  let assigned = false;
  let latest = 1;
  const detail = () => ({ ...ticket, status: assigned ? "assigned" : "waiting", assignee_id: assigned ? "staff-1" : null,
    title: "物流进度查询", has_more: false, messages: Array.from({ length: latest }, (_, i) => ({
      id: i + 1, source: "customer", content: i ? "明天急用，麻烦帮我看看。" : "我的快递两天没更新了，能查一下吗？", created_at: createdAt
    })) });
  await page.route("**/api/support/tickets?*", route => route.fulfill({ json: {
    tickets: [detail(), { ...ticket, id: "ticket-2", assignee_id: "staff-2" }], staff_id: "staff-1"
  } }));
  await page.route("**/tickets/ticket-2/messages?*", route => route.fulfill({ json: {
    ...ticket, id: "ticket-2", assignee_id: "staff-2", has_more: false
  } }));
  await page.route("**/tickets/ticket-1/claim", route => {
    assigned = true;
    return route.fulfill({ json: detail() });
  });
  await page.route("**/tickets/ticket-1/messages?*", route => {
    const after = Number(new URL(route.request().url()).searchParams.get("after_id"));
    return route.fulfill({ json: { ...detail(), messages: detail().messages.slice(after) } });
  });
  await page.route("**/tickets/ticket-1/messages", route => { sent++; return route.abort(); });
  await page.route("**/tickets/ticket-1/assist", route => {
    const data = route.request().postDataJSON();
    calls.push(data);
    if (data.tone === "brief") return route.abort();
    return route.fulfill({ json: { message_id: data.message_id, summary: data.message_id === 1
      ? "客户反映物流两天没有更新，希望查询包裹进度。" : "客户明天急用，需核实派送进度。",
      intent: "物流查询", sentiment: "焦急", steps: ["查看最新物流节点。", "联系承运方核实停滞原因。"],
      cautions: ["避免承诺未经核实的送达时间。"], source: "model",
      reply: data.tone === "warm" ? "让您久等了，我来核实。" : "您好，我来为您核实最新物流进度，确认后再回复您。" } });
  });
  const button = (name: string | RegExp) => page.getByRole("button", { name });
  const assistant = page.getByRole("complementary", { name: "智能客服助手" });
  const input = page.getByLabel("人工回复");
  await page.goto("/workbench");
  await page.getByRole("navigation").getByRole("button", { name: "客服待办" }).click();
  await button(/物流进度查询/).click();
  await expect(button("认领并接管")).toBeVisible();
  await expect(assistant).toHaveCount(0);
  await button("认领并接管").click();
  await expect(assistant).toContainText("AI 建议");
  await expect(input).toHaveValue("");
  expect(calls).toEqual([{ message_id: 1, tone: "standard" }]);
  const bounds = await assistant.boundingBox();
  expect(bounds!.x).toBeGreaterThan((await input.boundingBox())!.x);
  if (process.env.ASSIST_PREVIEW) await page.screenshot({ path: "../output/assistant-desktop.png" });
  await page.setViewportSize({ width: 390, height: 844 });
  await assistant.scrollIntoViewIfNeeded();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  expect((await assistant.boundingBox())!.y).toBeLessThan((await input.boundingBox())!.y);
  if (process.env.ASSIST_PREVIEW) await assistant.screenshot({ path: "../output/assistant-mobile.png" });
  await input.fill("客服写好的文字");
  await button("更温和").click();
  await expect(assistant).toContainText("让您久等了");
  expect(calls.at(-1)).toEqual({ message_id: 1, tone: "warm", draft: "客服写好的文字" });
  await button("采用草稿").click();
  await expect(input).toHaveValue("客服写好的文字");
  await button("确认替换").click();
  await expect(input).toHaveValue("让您久等了，我来核实。");
  await expect(input).toBeFocused();
  await button("更简洁").click();
  await expect(button("重试生成")).toBeVisible();
  await expect(input).toBeEditable();
  await button("重试生成").click();
  await expect(assistant).toContainText("物流两天");
  await button(/核对重复下单/).click();
  await expect(page.getByRole("heading", { name: ticket.title })).toBeVisible();
  await expect(assistant).toHaveCount(0);
  await button(/物流进度查询/).click();
  await expect(assistant).toContainText("物流两天");
  latest++;
  await button("刷新工单").click();
  await expect(assistant).toContainText("客户明天急用");
  expect(calls.map(call => call.message_id)).toEqual([1, 1, 1, 1, 2]);
  expect(sent).toBe(0);
});

test("closed ticket highlights agent risk and previews only the selected question and reply", async ({ page }) => {
  const messages = [
    { id: 21, source: "customer", content: "能保证今天收到吗？" },
    { id: 22, source: "agent", content: "保证今天收到。" },
    { id: 23, source: "customer", content: "在哪里可以查询物流进度？" },
    { id: 24, source: "staff", content: "请在订单详情中查看最新物流节点，送达时间以承运方更新为准。" }
  ].map(m => ({ ...m, created_at: createdAt }));
  const closed = { ...ticket, status: "closed", title: "查询包裹进度", closed_by: "staff-1", rating: 4 };
  await page.route("**/api/support/tickets?*", route => route.fulfill({ json: { staff_id: "staff-1", tickets: [closed] } }));
  await page.route("**/tickets/ticket-1/messages?*", route => route.fulfill({ json: {
    ...closed, has_more: false, messages: route.request().url().includes("after_id") ? [] : messages
  } }));
  await page.route("**/tickets/ticket-1/review", route => route.fulfill({ json: {
    quality: { counts: { agent: 1, staff: 1 }, hit_count: 1, risk_level: "high",
      hits: [{ source: "agent", message_id: 22, keyword: "保证", category: "过度承诺" }],
      suggestions: ["请以承运方记录为准，避免承诺送达时间。"] }, candidate: null
  } }));
  await page.route("**/tickets/ticket-1/faq-preview", route => {
    const pair = route.request().postDataJSON();
    return route.fulfill({ json: {
      question: messages.find(m => m.id === pair.question_id)?.content,
      answer: messages.find(m => m.id === pair.answer_id)?.content
    } });
  });
  await page.route("**/tickets/ticket-1/faq", route => {
    expect(route.request().postDataJSON()).toEqual({ question_id: 21, answer_id: 24 });
    return route.fulfill({ json: { id: 7, status: "pending_review" } });
  });
  await page.goto("/workbench");
  await page.getByRole("navigation").getByRole("button", { name: "客服待办" }).click();
  await page.getByRole("button", { name: "已结单", exact: true }).click();
  await page.getByRole("button", { name: /查询包裹进度/ }).click();
  const panel = page.getByRole("region", { name: "工单复盘" });
  await panel.getByRole("button", { name: /AI #22/ }).click();
  await expect(page.getByRole("article").filter({ hasText: "保证今天收到。" })).toBeFocused();
  await panel.getByRole("button", { name: "提取 FAQ" }).click();
  await expect(panel).toContainText("问：在哪里可以查询物流进度？");
  if (process.env.REVIEW_PREVIEW) await page.screenshot({ path: "../output/review-desktop.png", fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  if (process.env.REVIEW_PREVIEW) await panel.screenshot({ path: "../output/review-mobile.png" });
  await panel.getByRole("combobox", { name: "客户问题" }).selectOption("21");
  await expect(panel).toContainText("答：保证今天收到。");
  await panel.getByRole("combobox", { name: "客服回复" }).selectOption("24");
  await expect(panel).toContainText("答：请在订单详情中查看最新物流节点");
  await panel.getByRole("button", { name: "提交 FAQ 审核" }).click();
  await expect(panel).toContainText("FAQ #7 · 待审核");
});

test("customer links a verified order after opening the ticket without losing a draft", async ({ page }) => {
  let order: string | null = null;
  const detail = () => ({ ...ticket, order_id: order, has_more: false });
  await page.route("**/api/customer/tickets?*", route => route.fulfill({ json: { tickets: [detail()] } }));
  await page.route("**/api/customer/tickets/ticket-1/messages?*", route => route.fulfill({ json: detail() }));
  await page.route("**/api/customer/tickets/ticket-1/order", route => {
    expect(route.request().headers()["x-customer-key"]).toBe("customer-key");
    expect(route.request().headers()["x-staff-session"]).toBeUndefined();
    const body = route.request().postDataJSON();
    if (body.order_id !== "order-9") return route.fulfill({ status: 404, json: { detail: "该客户下找不到此订单。" } });
    order = body.order_id;
    return route.fulfill({ json: detail() });
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/customer");
  await page.getByLabel("客户消息").fill("补充说明");
  await page.getByRole("button", { name: "补充关联订单" }).click();
  const input = page.getByLabel("订单号", { exact: true });
  await input.fill("wrong");
  await page.getByRole("button", { name: "确认关联" }).click();
  await expect(page.getByRole("alert")).toContainText("找不到此订单");
  await expect(input).toHaveValue("wrong");
  await input.fill(" order-9 ");
  await page.getByRole("button", { name: "确认关联" }).click();
  await expect(page.getByText("关联订单 order-9")).toBeVisible();
  await expect(page.getByLabel("客户消息")).toHaveValue("补充说明");
  await expect(input).toHaveCount(0);
});

async function openAfterSales(page: Page) {
  await page.goto("/workbench");
  await page.getByRole("navigation").getByRole("button", { name: "售后待办" }).click({ timeout: 3000 });
}

test("assigned staff apply with a reason and see the persisted refund after reopening the ticket", async ({ page }) => {
  let requested = false;
  let staffId = "different-staff";
  await page.route("**/api/support/tickets?*", route => route.fulfill({ json: {
    tickets: [ticket], staff_id: staffId
  } }));
  await page.route(url => new RegExp("^/api/support/tickets/ticket-1(?:/messages)?$").test(url.pathname), route => route.fulfill({ json: {
    ...ticket, has_more: false, refund_supported: true, refund: requested ? refund : null
  } }));
  await page.route("**/api/support/tickets/ticket-1/refund", route => {
    expect(route.request().method()).toBe("POST");
    expect(route.request().headers()["x-staff-session"]).toBe("current-staff-key");
    expect(route.request().postDataJSON()).toEqual({ reason: "客户重复付款" });
    requested = true;
    return route.fulfill({ json: { refund } });
  });

  await page.goto("/workbench");
  await page.getByRole("navigation").getByRole("button", { name: "客服待办" }).click();
  await page.getByRole("button", { name: /核对重复下单/ }).click();
  await expect(page.getByRole("heading", { name: ticket.title })).toBeVisible();
  await expect(page.getByRole("button", { name: "提交退款申请" })).toHaveCount(0);
  staffId = "staff-1";
  await page.getByRole("button", { name: "刷新工单" }).click();
  await expect(page.getByRole("button", { name: "提交退款申请" })).toBeDisabled({ timeout: 3000 });
  await page.getByLabel("退款原因").fill("  客户重复付款  ");
  await page.getByRole("button", { name: "提交退款申请" }).click();
  const progress = page.getByRole("region", { name: "退款进度" });
  await expect(progress).toContainText("待审批");
  await expect(progress).toContainText("客户重复付款");
  await expect(page.getByRole("button", { name: "提交退款申请" })).toHaveCount(0);
  await page.reload();
  await page.getByRole("navigation").getByRole("button", { name: "客服待办" }).click();
  await page.getByRole("button", { name: /核对重复下单/ }).click();
  await expect(progress).toContainText("待审批");
});

test("customer sees the current local refund status in the ticket without staff audit details", async ({ page }) => {
  await page.route("**/api/customer/tickets?*", route => route.fulfill({ json: {
    tickets: [{ ...ticket, assignee_id: undefined }]
  } }));
  let status = "failed";
  await page.route(url => new RegExp("^/api/customer/tickets/ticket-1(?:/messages)?$").test(url.pathname), route => {
    expect(route.request().headers()["x-customer-key"]).toBe("customer-key");
    expect(route.request().headers()["x-staff-session"]).toBeUndefined();
    return route.fulfill({ json: {
      ...ticket, has_more: false, assignee_id: undefined,
      refund: { ...refund, status, failure_reason: "仅供内部使用的错误", review_note: "仅供内部使用的复核记录" }
    } });
  });

  await page.goto("/customer");
  const progress = page.getByRole("region", { name: "退款进度" });
  await expect(progress).toContainText("退款处理失败", { timeout: 3000 });
  await expect(progress).not.toContainText("客户重复付款");
  await expect(progress).not.toContainText("staff-1");
  await expect(progress).not.toContainText(/仅供内部使用/);
  await expect(page.getByRole("button", { name: "提交退款申请" })).toHaveCount(0);
  status = "executed";
  await expect(progress).toContainText("本地订单已标记为已退款");
  await expect(progress).toContainText("支付渠道到账状态请以实际记录为准");
});

test("supervisor uses the current staff identity to approve, execute and reject scoped refunds", async ({ page }) => {
  let first = "pending_approval";
  let second = "pending_approval";
  await page.route("**/api/support/after-sales?*", route => {
    const query = new URL(route.request().url()).searchParams;
    expect(query.get("offset")).toBe("0");
    expect(query.get("limit")).toBe("20");
    expect(route.request().headers()["x-staff-session"]).toBe("current-staff-key");
    const active = query.get("status") === "active";
    const refunds = [
      { ...refund, status: first },
      { ...refund, id: "refund-2", order_id: "order-10", status: second }
    ].filter(item => active === !["executed", "rejected"].includes(item.status));
    return route.fulfill({ json: { ...flags, refunds, faq_candidates: [] } });
  });
  await page.route("**/api/refunds/refund-*/*", route => {
    const action = new URL(route.request().url()).pathname.split("/").slice(-2).join("/");
    expect(route.request().method()).toBe("POST");
    expect(route.request().headers()["x-staff-session"]).toBe("current-staff-key");
    expect(route.request().postDataJSON()).toEqual({ account_id: "customer-9" });
    if (action === "refund-1/approve") first = "approved";
    else if (action === "refund-1/execute") first = "executed";
    else if (action === "refund-2/reject") second = "rejected";
    else throw new Error("Unexpected refund action");
    return route.fulfill({ json: { ...refund, status: action.endsWith("/reject") ? second : first } });
  });

  await openAfterSales(page);
  const firstRow = page.getByRole("listitem").filter({ hasText: "order-9" });
  const secondRow = page.getByRole("listitem").filter({ hasText: "order-10" });
  await firstRow.getByRole("button", { name: "批准退款" }).click();
  await expect(firstRow).toContainText("已批准");
  await firstRow.getByRole("button", { name: "执行退款" }).click();
  await expect(firstRow).toHaveCount(0);
  await secondRow.getByRole("button", { name: "拒绝退款" }).click();
  await expect(secondRow).toHaveCount(0);
  await page.getByRole("button", { name: "处理历史" }).click();
  await expect(firstRow).toContainText("本地订单已标记为已退款");
  await expect(firstRow).toContainText("支付渠道到账状态请以实际记录为准");
  await expect(secondRow).toContainText("已拒绝");
  await expect(page.getByRole("button", { name: /批准退款|执行退款|拒绝退款/ })).toHaveCount(0);
});

test("a failed execution refreshes the queue and a typed review moves it to history", async ({ page }) => {
  const note = "已经核对本地订单状态".repeat(65);
  let row = { ...refund, status: "approved", failure_reason: null as string | null,
    reviewed_at: null as number | null, reviewed_by: null as string | null, review_note: null as string | null };
  await page.route("**/api/support/after-sales?*", route => {
    const active = new URL(route.request().url()).searchParams.get("status") === "active";
    return route.fulfill({ json: { ...flags, refunds: active === !row.reviewed_at ? [row] : [], faq_candidates: [] } });
  });
  await page.route("**/api/refunds/refund-1/execute", route => {
    row = { ...row, status: "failed", failure_reason: "订单状态无法更新" };
    return route.fulfill({ status: 409, json: { detail: row.failure_reason } });
  });
  await page.route("**/api/support/after-sales/refunds/refund-1/review-failure", route => {
    expect(route.request().postDataJSON()).toEqual({ note });
    row = { ...row, reviewed_at: createdAt, reviewed_by: "supervisor-1", review_note: note };
    return route.fulfill({ json: { refund: row } });
  });

  await openAfterSales(page);
  await page.getByRole("button", { name: "执行退款" }).click();
  await expect(page.getByRole("listitem")).toContainText("退款处理失败");
  await expect(page.getByRole("listitem")).toContainText("订单状态无法更新");
  await expect(page.getByRole("button", { name: "确认复核" })).toBeDisabled();
  await page.getByLabel("复核说明").fill(` ${note} `);
  await page.getByRole("button", { name: "确认复核" }).click();
  await expect(page.getByRole("listitem")).toHaveCount(0);
  await page.getByRole("button", { name: "处理历史" }).click();
  await expect(page.getByRole("listitem")).toContainText(note);
  await expect(page.getByRole("listitem")).toContainText("supervisor-1");
  await expect(page.getByRole("button", { name: "确认复核" })).toHaveCount(0);
});

test("FAQ action opens the actual review editor for the candidate's customer account", async ({ page }) => {
  const candidate = { id: 7, account_id: "customer-9", question: "怎样查物流？", answer: "请查订单。", created_at: createdAt,
    score: 5, status: "pending_review" };
  await page.route("**/api/support/after-sales?*", route => route.fulfill({ json: {
    ...flags, refunds: [], faq_candidates: [{
      id: candidate.id, account_id: candidate.account_id, question: candidate.question, created_at: candidate.created_at
    }]
  } }));
  await page.route("**/api/quality-reviews?*", route => route.fulfill({ json: { reviews: [] } }));
  await page.route("**/api/faq-candidates?*", route => {
    const query = new URL(route.request().url()).searchParams;
    expect(query.get("account_id")).toBe(candidate.account_id);
    expect(query.get("candidate_id")).toBe("7");
    return route.fulfill({ json: { candidates: [candidate], can_review: true } });
  });
  await page.route("**/api/faq-candidates/7/review", route => {
    expect(route.request().postDataJSON()).toEqual({
      action: "publish", question: "怎样查物流？", answer: "在订单详情查看物流。", account_id: "customer-9"
    });
    candidate.status = "published";
    return route.fulfill({ json: candidate });
  });

  await openAfterSales(page);
  await page.getByRole("listitem").filter({ hasText: candidate.question }).getByRole("button", { name: "前往审核" }).click();
  await expect(page.getByRole("heading", { name: "质检复盘" })).toBeVisible();
  await expect(page.getByRole("textbox", { name: "客户账号" })).toHaveValue("customer-9");
  await page.getByRole("textbox", { name: "答案" }).fill("在订单详情查看物流。");
  await page.getByRole("button", { name: "批准并发布" }).click();
  await expect(page.getByText("已发布", { exact: true })).toBeVisible();
});

test("an earlier review response leaves another focused FAQ from the same account open", async ({ page }) => {
  const first = { id: 7, account_id: "100000", question: "怎样查物流？", answer: "请查订单。", created_at: createdAt,
    score: 5, status: "pending_review" };
  const second = { ...first, id: 8, question: "在哪里看签收信息？" };
  let releaseReview!: () => void;
  let releaseSecond!: () => void;
  const postReply = new Promise<void>(resolve => { releaseReview = resolve; });
  const secondReply = new Promise<void>(resolve => { releaseSecond = resolve; });
  await page.route("**/api/support/after-sales?*", route => route.fulfill({ json: {
    ...flags, refunds: [], faq_candidates: [first, second].map(({ id, account_id, question, created_at }) =>
      ({ id, account_id, question, created_at }))
  } }));
  await page.route("**/api/quality-reviews?*", route => route.fulfill({ json: { reviews: [] } }));
  await page.route("**/api/faq-candidates?*", async route => {
    const isSecond = new URL(route.request().url()).searchParams.get("candidate_id") === "8";
    if (isSecond) await secondReply;
    await route.fulfill({ json: { candidates: [isSecond ? second : first], can_review: true } });
  });
  await page.route("**/api/faq-candidates/7/review", async route => {
    await postReply;
    first.status = "published";
    await route.fulfill({ json: first });
  });

  await openAfterSales(page);
  const openCandidate = (question: string) => page.getByRole("listitem").filter({ hasText: question })
    .getByRole("button", { name: "前往审核" }).click();
  await openCandidate(first.question);
  const reviewSent = page.waitForRequest("**/api/faq-candidates/7/review");
  await page.getByRole("button", { name: "批准并发布" }).click();
  await reviewSent;
  await page.getByRole("navigation").getByRole("button", { name: "售后待办" }).click();
  const secondRequested = page.waitForRequest(request => new URL(request.url()).searchParams.get("candidate_id") === "8");
  await openCandidate(second.question);
  await secondRequested;
  const reviewFinished = page.waitForResponse("**/api/faq-candidates/7/review");
  releaseReview();
  await (await reviewFinished).finished();
  await page.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
  releaseSecond();
  await expect(page.getByRole("textbox", { name: "问题" })).toHaveValue(second.question);
});

test("queue role flags hide approval and FAQ review actions for non-reviewers", async ({ page }) => {
  await page.route("**/api/support/after-sales?*", route => route.fulfill({ json: {
    can_approve_refunds: false, can_review_faq: false, refund_supported: true,
    refunds: [refund], faq_candidates: [{ id: 7, account_id: "customer-9", question: "怎样查物流？", created_at: createdAt }]
  } }));
  await openAfterSales(page);
  await expect(page.getByRole("listitem").filter({ hasText: "order-9" })).toContainText("待审批");
  await expect(page.getByRole("button", { name: /批准退款|执行退款|拒绝退款|前往审核/ })).toHaveCount(0);
});
