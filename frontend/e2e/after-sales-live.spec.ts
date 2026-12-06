import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";

async function signIn(page: Page, key: string) {
  await page.goto("/workbench");
  await page.getByRole("navigation").getByRole("button", { name: "接入配置" }).click();
  await page.getByText("高级设置：后台访问权限", { exact: true }).click();
  await page.getByPlaceholder("填写管理员提供的后台访问密钥").fill(key);
  await page.locator(".access-settings").getByRole("button", { name: "保存", exact: true }).click();
}

test("assigned staff, supervisor and customer complete a refund and pending FAQ review using MySQL", async ({ page, browser }) => {
  const baseURL = process.env.TICKET_E2E_BASE_URL;
  test.skip(!baseURL, "Requires the application and MySQL test server.");
  test.setTimeout(60_000);
  const supervisorKey = process.env.TICKET_E2E_STAFF_KEY || "test-ticket-browser-staff";
  const account = process.env.TICKET_E2E_ACCOUNT || "100000";
  const supervisorHeaders = { "X-API-Key": supervisorKey };
  const suffix = String(Date.now());
  const order = "after-sales-order-" + suffix;
  const subject = "售后咨询 " + suffix;
  const question = "售后说明 " + suffix.slice(-7);

  const imported = await page.request.post("/api/admin/business/import", {
    headers: supervisorHeaders,
    data: { orders: [{ order_id: order, account_id: account, status: "shipped", product_name: "售后验收商品" }] },
  });
  expect(imported.status()).toBe(200);
  const employee = await page.request.post("/api/admin/staff", {
    headers: supervisorHeaders,
    data: { id: "after-sales-agent-" + suffix, role: "agent", accounts: [account] },
  });
  expect(employee.status()).toBe(201);
  const agentKey = (await employee.json()).api_key;
  const candidate = await page.request.post("/api/faqs", {
    headers: { "X-API-Key": agentKey },
    data: { account_id: account, question, answer: "请联系售后客服处理。", score: 5 },
  });
  expect(candidate.status()).toBe(200);

  await page.goto("/customer");
  await page.getByLabel("客户访问密钥").fill(process.env.TICKET_E2E_CUSTOMER_KEY || "test-ticket-browser-customer");
  await page.getByRole("button", { name: "进入客服" }).click();
  await page.getByRole("button", { name: "新建对话" }).click();
  await page.getByLabel("订单号（选填）").fill(order);
  await page.getByLabel("客户消息").fill(subject);
  await page.getByRole("button", { name: "发送消息" }).click();
  const handoff = page.getByRole("button", { name: "转人工" });
  await expect(handoff.or(page.getByText("等待人工", { exact: true })).first()).toBeVisible();
  if (await handoff.isVisible()) await handoff.click();

  const staffContext = await browser.newContext({ baseURL });
  const supervisorContext = await browser.newContext({ baseURL });
  try {
    const desk = await staffContext.newPage();
    await signIn(desk, agentKey);
    await desk.getByRole("navigation").getByRole("button", { name: "客服待办" }).click();
    await desk.getByRole("button", { name: new RegExp(subject) }).click();
    await desk.getByRole("button", { name: "认领并接管" }).click();
    await desk.getByLabel("退款原因").fill("验收退款申请");
    await desk.getByRole("button", { name: "提交退款申请" }).click();
    const progress = page.getByRole("region", { name: "退款进度" });
    await expect(progress.getByText("待审批", { exact: true })).toBeVisible();

    const supervisor = await supervisorContext.newPage();
    await signIn(supervisor, supervisorKey);
    await supervisor.getByRole("navigation").getByRole("button", { name: "售后待办" }).click();
    const refund = supervisor.getByRole("listitem").filter({ hasText: order });
    await refund.getByRole("button", { name: "批准退款" }).click();
    await refund.getByRole("button", { name: "执行退款" }).click();
    await expect(progress.getByText("本地订单已标记为已退款", { exact: true })).toBeVisible();

    await supervisor.getByRole("button", { name: "处理历史" }).click();
    await expect(refund.getByText("本地订单已标记为已退款", { exact: true })).toBeVisible();
    await supervisor.getByRole("button", { name: "待处理" }).click();
    const faq = supervisor.getByRole("listitem").filter({ hasText: question });
    await faq.getByRole("button", { name: "前往审核" }).click();
    await expect(supervisor.getByLabel("问题", { exact: true })).toHaveValue(question);
    await supervisor.getByRole("button", { name: "批准并发布" }).click();
    await expect(supervisor.getByText("已发布", { exact: true })).toBeVisible();
  } finally {
    await staffContext.close();
    await supervisorContext.close();
  }
});
