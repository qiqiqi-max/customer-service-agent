import { expect, test } from "@playwright/test";

test("customer and staff complete an actual persisted support ticket", async ({ page, browser }) => {
  const baseURL = process.env.TICKET_E2E_BASE_URL;
  test.skip(!baseURL, "Requires the ticket test backend and MySQL.");
  const customerKey = process.env.TICKET_E2E_CUSTOMER_KEY || "test-ticket-browser-customer";
  const staffKey = process.env.TICKET_E2E_STAFF_KEY || "test-ticket-browser-staff";
  const subject = "订单进度 " + Date.now();

  await page.goto("/customer");
  await expect(page.getByRole("heading", { name: "在线客服" })).toBeVisible();
  await page.getByLabel("客户访问密钥").fill(customerKey);
  await page.getByRole("button", { name: "进入客服" }).click();
  await page.getByRole("button", { name: "新建对话" }).click();
  await page.getByLabel("客户消息").fill(subject);
  await page.getByRole("button", { name: "发送消息" }).click();
  await expect(page.getByRole("log").getByText("智能客服")).toBeVisible();
  await page.getByRole("button", { name: "转人工" }).click();
  await expect(page.getByRole("status").filter({ hasText: "等待人工" })).toBeVisible();

  const staff = await browser.newContext({ baseURL });
  try {
    const desk = await staff.newPage();
    await desk.goto("/workbench");
    await desk.getByRole("navigation").getByRole("button", { name: "接入配置" }).click();
    await desk.getByText("高级设置：后台访问权限", { exact: true }).click();
    await desk.getByPlaceholder("填写管理员提供的后台访问密钥").fill(staffKey);
    await desk.locator(".access-settings").getByRole("button", { name: "保存", exact: true }).click();
    await desk.getByRole("navigation").getByRole("button", { name: "客服待办" }).click();
    await desk.getByRole("button", { name: new RegExp(subject) }).click();
    await desk.getByRole("button", { name: "认领并接管" }).click();
    await expect(page.getByRole("status").filter({ hasText: "人工处理中" })).toBeVisible();
    await desk.getByLabel("人工回复").fill("人工客服已为你核对订单。");
    await desk.getByRole("button", { name: "发送回复" }).click();
    await expect(page.getByRole("log").getByText("人工客服已为你核对订单。")).toBeVisible();
    await desk.getByRole("button", { name: "结单", exact: true }).click();
    await expect(page.getByRole("status").filter({ hasText: "已结单" })).toBeVisible();

    await page.reload();
    await expect(page.getByRole("log").getByText("人工客服已为你核对订单。")).toBeVisible();
    await expect(page.getByRole("status").filter({ hasText: "已结单" })).toBeVisible();
    await expect(page.getByRole("button", { name: "发送消息" })).toHaveCount(0);
    await desk.reload();
    await desk.getByRole("navigation").getByRole("button", { name: "客服待办" }).click();
    await desk.getByRole("button", { name: "已结单", exact: true }).click();
    await desk.getByRole("button", { name: new RegExp(subject) }).click();
    await expect(desk.getByRole("log").getByText("人工客服已为你核对订单。")).toBeVisible();
    await expect(desk.getByRole("status").filter({ hasText: "已结单" })).toBeVisible();
  } finally {
    await staff.close();
  }
});
