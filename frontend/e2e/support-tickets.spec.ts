import { signIn } from "./staff";
import { expect, test } from "@playwright/test";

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
