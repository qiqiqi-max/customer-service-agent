import { sessionHeaders, signIn } from "./staff";
import { expect, test } from "@playwright/test";

test("a transfer updates both desks and keeps handoff notes private", async ({ page, browser }) => {
  const baseURL = process.env.TICKET_E2E_BASE_URL;
  test.skip(!baseURL, "Requires the ticket test backend and MySQL.");
  test.setTimeout(60000);
  const account = process.env.TICKET_E2E_ACCOUNT || "100000";
  const headers = await sessionHeaders(page.request);
  const recipient = "transfer-" + Date.now();
  const created = await page.request.post("/api/admin/staff", {
    headers, data: { id: recipient, role: "agent", accounts: [account] }
  });
  expect(created.status()).toBe(201);
  await sessionHeaders(page.request, recipient, (await created.json()).temporary_password);
  const customer = { "X-Customer-Key": process.env.TICKET_E2E_CUSTOMER_KEY || "test-ticket-browser-customer" };
  const title = "转交验收 " + Date.now();
  const result = await page.request.post("/api/customer/tickets", { headers: customer, data: { message: title } });
  const customerPath = "/api/customer/tickets/" + (await result.json()).id;
  await page.request.post(customerPath + "/handoff", { headers: customer });
  const other = await browser.newContext({ baseURL });
  try {
    const colleague = await other.newPage();
    await signIn(page);
    await signIn(colleague, recipient);
    for (const desk of [page, colleague]) {
      await desk.getByRole("navigation").getByRole("button", { name: "客服待办" }).click();
    }
    await page.getByRole("button", { name: new RegExp(title) }).click();
    await page.getByRole("button", { name: "认领并接管" }).click();
    await page.getByRole("button", { name: "加急", exact: true }).click();
    await expect(page.getByRole("button", { name: "取消加急" })).toBeVisible();
    await page.getByRole("button", { name: /内部备注/ }).click();
    await page.getByLabel("备注内容").fill("已与仓库核实缺货");
    await page.getByRole("button", { name: "保存备注" }).click();
    await expect(page.getByLabel("备注内容")).toHaveValue("");
    await colleague.getByLabel("筛选工单").selectOption("mine");
    const incoming = colleague.getByRole("button", { name: new RegExp(title) });
    await expect(incoming).toHaveCount(0);
    await page.getByRole("button", { name: "转交工单" }).click();
    await page.getByLabel("接收人").selectOption(recipient);
    await page.getByLabel("转交原因").fill("请跟进补货日期");
    await page.getByRole("button", { name: "确认转交" }).click();
    await expect(page.getByLabel("人工回复")).toHaveCount(0);
    await expect(incoming).toContainText("1 未读");
    await incoming.click();
    await expect(incoming).not.toContainText("未读");
    await colleague.getByRole("button", { name: /内部备注/ }).click();
    await expect(colleague.getByText("已与仓库核实缺货")).toBeVisible();
    await expect(colleague.getByText(/请跟进补货日期/)).toBeVisible();
    await colleague.getByLabel("人工回复").fill("正在为您核实到货时间。");
    await colleague.getByRole("button", { name: "发送回复" }).click();
    await expect(page.getByRole("log")).toContainText("正在为您核实到货时间。");
    const customerDetail = await (await page.request.get(customerPath, { headers: customer })).text();
    expect(customerDetail).toContain("正在为您核实到货时间。");
    expect(customerDetail).not.toMatch(/已与仓库核实缺货|请跟进补货日期|transfer-/);
  } finally {
    await other.close();
  }
});

test("customer and staff complete an actual persisted support ticket", async ({ page, browser }) => {
  const baseURL = process.env.TICKET_E2E_BASE_URL;
  test.skip(!baseURL, "Requires the ticket test backend and MySQL.");
  const customerKey = process.env.TICKET_E2E_CUSTOMER_KEY || "test-ticket-browser-customer";
  const reads: string[] = [];
  let lastReadAt = Date.now();
  page.on("request", request => {
    if (request.method() === "GET" && request.url().includes("/api/customer/tickets")) {
      reads.push(request.url());
      lastReadAt = Date.now();
    }
  });
  const subject = "订单进度 " + Date.now();

  await page.goto("/customer");
  await expect(page.getByRole("heading", { name: "在线客服" })).toBeVisible();
  await page.getByLabel("客户访问密钥").fill(customerKey);
  await page.getByRole("button", { name: "进入客服" }).click();
  const preference = page.getByRole("combobox", { name: /AI 回复偏好/ });
  await preference.selectOption("brief");
  await expect(page.getByText(/保存至/)).toBeVisible();
  await page.reload();
  await expect(preference).toHaveValue("brief");
  await preference.selectOption("");
  await expect(page.getByText(/仅保存所选风格/)).toBeVisible();
  await page.getByRole("button", { name: "新建对话" }).click();
  await page.getByLabel("客户消息").fill(subject);
  await page.getByRole("button", { name: "发送消息" }).click();
  await expect(page.getByRole("log").getByText("智能客服")).toBeVisible();
  await expect.poll(() => reads.some(url => url.endsWith("/events"))).toBe(true);
  // A healthy stream must stay idle beyond both the fallback and the old 5s refund poll.
  lastReadAt = Date.now();
  await expect.poll(() => Date.now() - lastReadAt, { timeout: 12000, intervals: [150] })
    .toBeGreaterThanOrEqual(5500);
  await page.getByRole("button", { name: "转人工" }).click();
  await expect(page.getByRole("status").filter({ hasText: "等待人工" })).toBeVisible();

  const staff = await browser.newContext({ baseURL });
  try {
    const desk = await staff.newPage();
    await signIn(desk);
    await desk.getByRole("navigation").getByRole("button", { name: "客服待办" }).click();
    await desk.getByRole("button", { name: new RegExp(subject) }).click();
    await desk.getByRole("button", { name: "认领并接管" }).click();
    await expect(page.getByRole("status").filter({ hasText: "人工处理中" })).toBeVisible();
    const assistant = desk.getByRole("complementary", { name: "智能客服助手" });
    await expect(assistant).toContainText("本地建议");
    await expect(desk.getByLabel("人工回复")).toHaveValue("");
    await assistant.getByRole("button", { name: "采用草稿" }).click();
    await expect(desk.getByLabel("人工回复")).toBeFocused();
    await expect(desk.getByLabel("人工回复")).not.toHaveValue("");
    // The customer side must never expose the staff-only AI execution trace.
    await expect(page.getByRole("region", { name: "AI 执行轨迹" })).toHaveCount(0);
    await expect(page.getByText("AI 执行轨迹")).toHaveCount(0);
    const trace = desk.getByRole("region", { name: "AI 执行轨迹" });
    await desk.getByRole("button", { name: "AI 执行轨迹" }).click();
    await expect(trace).toBeVisible();
    const run = trace.locator(".run-row summary").first();
    await run.click();
    await expect(trace.getByText("模拟回复").first()).toBeVisible();
    const inspect = trace.getByRole("button", { name: "查看提问" }).first();
    await expect(inspect).toBeVisible();
    await inspect.click();
    await expect(desk.getByRole("log").locator(":focus")).toContainText(subject);
    await run.click();
    await expect(trace.getByText("模拟回复").first()).toBeHidden();
    await desk.getByLabel("人工回复").fill("人工客服已为你核对订单。");
    await desk.getByRole("button", { name: "发送回复" }).click();
    await expect(page.getByRole("log").getByText("人工客服已为你核对订单。")).toBeVisible();
    expect(reads.some(url => url.includes("after_id="))).toBe(true);
    await desk.getByRole("button", { name: "结单", exact: true }).click();
    await expect(page.getByRole("status").filter({ hasText: "已结单" })).toBeVisible();

    await page.reload();
    await expect(page.getByRole("log").getByText("人工客服已为你核对订单。")).toBeVisible();
    await expect(page.getByRole("status").filter({ hasText: "已结单" })).toBeVisible();
    await expect(page.getByRole("button", { name: "发送消息" })).toHaveCount(0);
    await page.getByRole("button", { name: "5 分" }).click();
    await expect(page.getByText("感谢评价，可修改")).toBeVisible();
    await desk.reload();
    await desk.getByRole("navigation").getByRole("button", { name: "客服待办" }).click();
    await desk.getByRole("button", { name: "已结单", exact: true }).click();
    await desk.getByRole("button", { name: new RegExp(subject) }).click();
    await expect(desk.getByRole("log").getByText("人工客服已为你核对订单。")).toBeVisible();
    await expect(desk.getByRole("status").filter({ hasText: "已结单" })).toBeVisible();
    await desk.getByRole("navigation").getByRole("button", { name: "运营看板" }).click();
    await expect(desk.getByText("5.0 / 5")).toBeVisible();
    await desk.locator(".run-row summary").first().click();
    await expect(desk.getByText("模拟回复").first()).toBeVisible();
    await desk.setViewportSize({width: 390, height: 844});
    await desk.getByRole("button", {name: "近 30 天"}).click();
    await expect(desk.locator(".ops-chart div")).toHaveCount(30);
    expect(await desk.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy();
  } finally {
    await staff.close();
  }
});


test("staff verify an AI reply, correct it privately and resolve it without sending", async ({ page, request }) => {
  test.skip(!process.env.TICKET_E2E_BASE_URL, "Requires the isolated ticket test server.");
  const headers = { "X-Customer-Key": process.env.TICKET_E2E_CUSTOMER_KEY || "test-ticket-browser-customer" };
  const subject = "请核实物流进度 " + Date.now();
  const result = await request.post("/api/customer/tickets", { headers, data: { message: subject } });
  const id = (await result.json()).id;
  const path = "/api/customer/tickets/" + id;
  const detail = async () => (await request.get(path, { headers })).json();
  await expect.poll(async () => (await detail()).messages.at(-1)?.source).toBe("agent");
  await request.post(path + "/handoff", { headers });
  await signIn(page);
  await page.getByRole("navigation").getByRole("button", { name: "客服待办" }).click();
  const row = page.getByRole("button", { name: new RegExp(subject) });
  await row.click();
  await page.getByRole("button", { name: "认领并接管" }).click();
  const draft = page.getByLabel("人工回复");
  await draft.fill("原来的草稿");
  const before = await detail();
  const open = page.getByRole("button", { name: /AI 回复复核/ });
  await open.click();
  await expect(page.getByText("物流查询", { exact: true }).first()).toBeVisible();
  await page.getByRole("button", { name: "需要纠正" }).click();
  await page.getByLabel("问题类型").selectOption("business");
  const correction = "请提供需要查询的订单号，我会为您核对物流。";
  await page.getByLabel("修正建议").fill(correction);
  await page.getByRole("button", { name: "保存纠正" }).click();
  await expect(row).toContainText("待纠正");
  await expect(draft).toHaveValue("原来的草稿");
  await page.getByLabel("筛选工单").selectOption("needs_fix");
  await row.click();
  await open.click();
  const adopt = page.getByRole("button", { name: "填入回复" });
  page.once("dialog", dialog => dialog.dismiss());
  await adopt.click();
  await expect(draft).toHaveValue("原来的草稿");
  page.once("dialog", dialog => dialog.accept());
  await adopt.click();
  await expect(draft).toHaveValue(correction);
  await page.getByRole("button", { name: "标记已处理" }).click();
  await expect(row).toHaveCount(0);
  expect(await detail()).toEqual(before);
});

test("customer falls back to polling, pages history and reconnects", async ({ page, request }) => {
  test.skip(!process.env.TICKET_E2E_BASE_URL, "Requires the ticket test backend and MySQL.");
  const key = process.env.TICKET_E2E_CUSTOMER_KEY || "test-ticket-browser-customer";
  const headers = { "X-Customer-Key": key };
  const base = "/api/customer/tickets";
  const subject = "分页验证 " + Date.now();
  const result = await request.post(base, { headers, data: { message: subject } });
  const path = base + "/" + (await result.json()).id;
  await request.post(path + "/handoff", { headers });
  for (let i = 0; i < 31; i++) {
    expect((await request.post(path + "/messages", { headers, data: { message: "历史" + i } })).ok()).toBeTruthy();
  }
  let offline = true;
  await page.route("**/tickets/events", route => offline ? route.abort() : route.continue());
  await page.addInitScript(value => sessionStorage.setItem("csa.customerKey", value), key);
  await page.goto("/customer");
  await page.getByRole("button", { name: new RegExp(subject) }).click();
  const log = page.getByRole("log");
  await expect(log.locator("article")).toHaveCount(30);
  await log.getByRole("button", { name: "加载更早消息" }).click();
  await expect(log.getByText(subject)).toBeVisible();
  await request.post(path + "/messages", { headers, data: { message: "断线补齐" } });
  await expect(log.getByText("断线补齐")).toHaveCount(1);
  const online = page.waitForResponse(r => r.url().endsWith("/events") && r.status() === 200);
  offline = false;
  await online;
  await request.post(path + "/messages", { headers, data: { message: "重连成功" } });
  await expect(log.getByText("重连成功")).toHaveCount(1);
  await expect(log.getByText(subject)).toHaveCount(1);
});
