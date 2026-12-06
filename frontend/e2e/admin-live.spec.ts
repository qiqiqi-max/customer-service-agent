import { expect, test } from "@playwright/test";

test("administrator provisions and revokes staff and imports an order that a customer can link", async ({ page, browser }) => {
  const baseURL = process.env.TICKET_E2E_BASE_URL;
  test.skip(!baseURL, "Requires the application and MySQL test server.");
  const suffix = String(Date.now());
  const employee = "review-agent-" + suffix;
  const order = "review-order-" + suffix;
  const product = "验收商品" + suffix;
  const tracking = "review-track-" + suffix;

  await page.goto("/workbench");
  await page.getByRole("navigation").getByRole("button", { name: "接入配置" }).click();
  await page.getByText("高级设置：后台访问权限", { exact: true }).click();
  await page.getByPlaceholder("填写管理员提供的后台访问密钥")
    .fill(process.env.TICKET_E2E_STAFF_KEY || "test-ticket-browser-staff");
  await page.locator(".access-settings").getByRole("button", { name: "保存", exact: true }).click();
  await page.getByRole("navigation").getByRole("button", { name: "员工与业务管理" }).click();
  await page.getByLabel("员工 ID", { exact: true }).fill(employee);
  await page.getByLabel("客户账号范围", { exact: true }).fill("100000");
  const creation = page.waitForResponse(r => new URL(r.url()).pathname === "/api/admin/staff" && r.request().method() === "POST");
  await page.getByRole("button", { name: "创建员工" }).click();
  const created = await creation;
  expect(created.status()).toBe(201);
  const credentials = await created.json();
  const issuedKey = { "X-API-Key": credentials.api_key };
  expect((await page.request.get("/api/support/tickets", { headers: issuedKey })).status()).toBe(200);

  const imported = {
    products: [{ language: "zh", name: product, description: "运营导入验收", cover_image: "" }],
    orders: [{ order_id: order, account_id: "100000", status: "shipped", product_name: product, tracking_number: tracking }],
    tracking_events: [{
      tracking_number: tracking, event_time: "2026-12-06 09:00:00", status: "运输中",
      location: "仓库", description: "已交物流",
    }],
  };
  await page.getByLabel("JSON 数据", { exact: true }).fill(JSON.stringify(imported));
  await page.getByRole("button", { name: "导入数据" }).click();
  await expect(page.getByRole("status").filter({ hasText: /商品 1 条.*订单 1 条.*物流事件 1 条/ })).toBeVisible();

  const visitor = await browser.newContext({ baseURL });
  try {
    const customer = await visitor.newPage();
    await customer.goto("/customer");
    await customer.getByLabel("客户访问密钥").fill(process.env.TICKET_E2E_CUSTOMER_KEY || "test-ticket-browser-customer");
    await customer.getByRole("button", { name: "进入客服" }).click();
    await customer.getByRole("button", { name: "新建对话" }).click();
    await customer.getByLabel("订单号（选填）").fill(order);
    await customer.getByLabel("客户消息").fill("查询刚导入的订单 " + suffix);
    const opening = customer.waitForResponse(r =>
      new URL(r.url()).pathname === "/api/customer/tickets" && r.request().method() === "POST");
    await customer.getByRole("button", { name: "发送消息" }).click();
    const opened = await opening;
    expect(opened.status()).toBe(201);
    const ticket = await opened.json();
    await expect(customer.getByText("关联订单 " + order)).toBeVisible();
    expect((await page.request.post("/api/support/tickets/" + ticket.id + "/claim", { headers: issuedKey })).status())
      .toBe(200);
    await expect(customer.getByRole("status").filter({ hasText: "人工处理中" })).toBeVisible();

    const row = page.getByRole("listitem").filter({ hasText: employee });
    await row.getByRole("button", { name: "停用" }).click();
    await expect(row.getByRole("button", { name: "启用" })).toBeVisible();
    expect((await page.request.get("/api/support/tickets", { headers: issuedKey })).status()).toBe(401);
    await expect(customer.getByRole("status").filter({ hasText: "等待人工" })).toBeVisible();
  } finally {
    await visitor.close();
  }
});
