import { expect, test } from "@playwright/test";
import { signIn, sessionHeaders } from "./staff";

test("assigned staff, supervisor and customer complete a refund and pending FAQ review using MySQL", async ({ page, browser }) => {
  const baseURL = process.env.TICKET_E2E_BASE_URL;
  test.skip(!baseURL, "Requires the application and MySQL test server.");
  test.setTimeout(60_000);
  const account = process.env.TICKET_E2E_ACCOUNT || "100000";
  const supervisorHeaders = await sessionHeaders(page.request);
  const suffix = String(Date.now());
  const order = "after-sales-order-" + suffix;
  const subject = "售后咨询 " + suffix;
  const question = "如何查看退款进度？" + suffix.slice(-7);
  const sanitized = question.normalize("NFKC") + " 联系电话 [已脱敏]";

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
  const agent = "after-sales-agent-" + suffix;
  await sessionHeaders(page.request, agent, (await employee.json()).temporary_password);

  await page.goto("/customer");
  await page.getByLabel("客户访问密钥").fill(process.env.TICKET_E2E_CUSTOMER_KEY || "test-ticket-browser-customer");
  await page.getByRole("button", { name: "进入客服" }).click();
  await page.getByRole("button", { name: "新建对话" }).click();
  await page.getByLabel("客户消息").fill(subject);
  await page.getByRole("button", { name: "发送消息" }).click();
  const handoff = page.getByRole("button", { name: "转人工" });
  await expect(handoff.or(page.getByText("等待人工", { exact: true })).first()).toBeVisible();
  if (await handoff.isVisible()) await handoff.click();

  const staffContext = await browser.newContext({ baseURL });
  const supervisorContext = await browser.newContext({ baseURL });
  try {
    const desk = await staffContext.newPage();
    await signIn(desk, agent);
    await desk.getByRole("navigation").getByRole("button", { name: "客服待办" }).click();
    await desk.getByRole("button", { name: new RegExp(subject) }).click();
    await desk.getByRole("button", { name: "认领并接管" }).click();
    await desk.getByRole("button", { name: "补充关联订单" }).click();
    await desk.getByLabel("订单号", { exact: true }).fill(order);
    await desk.getByRole("button", { name: "确认关联" }).click();
    await expect(page.getByText("关联订单 " + order)).toBeVisible();
    await desk.getByLabel("退款原因").fill("验收退款申请");
    await desk.getByRole("button", { name: "提交退款申请" }).click();
    const progress = page.getByRole("region", { name: "退款进度" });
    await expect(progress.getByText("待审批", { exact: true })).toBeVisible();

    const supervisor = await supervisorContext.newPage();
    await signIn(supervisor);
    await supervisor.getByRole("navigation").getByRole("button", { name: "售后待办" }).click();
    const refund = supervisor.getByRole("listitem").filter({ hasText: order });
    await refund.getByRole("button", { name: "批准退款" }).click();
    await refund.getByRole("button", { name: "执行退款" }).click();
    await expect(progress.getByText("本地订单已标记为已退款", { exact: true })).toBeVisible();

    await supervisor.getByRole("button", { name: "处理历史" }).click();
    await expect(refund.getByText("本地订单已标记为已退款", { exact: true })).toBeVisible();
    await page.getByLabel("客户消息").fill(question + " 联系电话 13812345678");
    await page.getByRole("button", { name: "发送消息" }).click();
    await expect(desk.getByRole("log")).toContainText(question);
    await desk.getByLabel("人工回复").fill("可以在原会话查看退款进度。");
    await desk.getByRole("button", { name: "发送回复" }).click();
    await expect(page.getByRole("log")).toContainText("原会话查看退款进度");
    await desk.getByRole("button", { name: "结单", exact: true }).click();
    await page.getByRole("button", { name: "5 分" }).click();
    const review = desk.getByRole("region", { name: "工单复盘" });
    await expect(review).toContainText("客户评价 5 分");
    await expect(review).toContainText("人工回复 1 条");
    await review.getByRole("button", { name: "提取 FAQ" }).click();
    await expect(review).toContainText("联系电话 [已脱敏]");
    await expect(review).toContainText("答：可以在原会话查看退款进度。");
    await review.getByRole("button", { name: "提交 FAQ 审核" }).click();
    await expect(review).toContainText("待审核");
    await supervisor.getByRole("button", { name: "待处理" }).click();
    const faq = supervisor.getByRole("listitem").filter({ hasText: sanitized });
    await expect(faq).toBeVisible();
    await faq.getByRole("button", { name: "前往审核" }).click();
    await expect(supervisor.getByLabel("问题", { exact: true })).toHaveValue(sanitized);
    await supervisor.getByLabel("问题", { exact: true }).fill("如何查看退款进度？");
    await supervisor.getByRole("button", { name: "批准并发布" }).click();
    await expect(supervisor.getByText("已发布", { exact: true })).toBeVisible();
    await review.getByRole("button", { name: "刷新复盘" }).click();
    await expect(review).toContainText("已发布");
  } finally {
    await staffContext.close();
    await supervisorContext.close();
  }
});
