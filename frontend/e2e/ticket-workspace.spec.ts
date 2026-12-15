import { expect, test } from "@playwright/test";
import { mockSession } from "./staff";

test("queue filters, read receipts and three private drafts follow the selected ticket", async ({ page }) => {
  await page.route(url => url.pathname.startsWith("/api/"), route => route.abort());
  await mockSession(page);
  await page.route("**/api/products", route => route.fulfill({ json: { products: [] } }));
  await page.route("**/api/conversations?*", route => route.fulfill({ json: { conversations: [], total: 0 } }));
  await page.route("**/health", route => route.fulfill({ json: { status: "ok" } }));
  const now = Math.floor(Date.now() / 1000);
  const rows = ["物流停滞，明天急用", "退货地址确认"].map((title, i) => ({
    id: "desk-" + i, title, account_id: "客户 " + (6100 + i), order_id: "SF2026050" + i,
    assignee_id: "小林", status: "assigned", priority: i ? "normal" : "urgent",
    waiting_since: now - (i ? 60 : 960), unread_count: 1, latest_customer_id: 10 + i,
    messages: [{ id: 10 + i, source: "customer", content: title, created_at: now - 960 }],
    has_more: false, refund_supported: true
  }));
  const read: number[] = [];
  await page.route("**/api/support/tickets?*", route => {
    const params = new URL(route.request().url()).searchParams;
    const result = rows.filter(row => row.order_id.includes(params.get("q") || "")
      && (params.get("view") !== "urgent" || row.priority === "urgent"));
    return route.fulfill({ json: { tickets: result, staff_id: "小林" } });
  });
  await page.route("**/tickets/desk-*/messages?*", route => {
    const url = new URL(route.request().url());
    const row = rows.find(item => url.pathname.includes(item.id))!;
    return route.fulfill({ json: { ...row, messages: url.searchParams.has("after_id") ? [] : row.messages } });
  });
  await page.route("**/tickets/desk-*/read", route => {
    const { message_id } = route.request().postDataJSON();
    read.push(message_id);
    rows.find(row => row.latest_customer_id === message_id)!.unread_count = 0;
    return route.fulfill({ json: { message_id } });
  });
  await page.route("**/tickets/desk-*/assist", route => route.fulfill({ json: {
    message_id: route.request().postDataJSON().message_id, summary: "客户希望尽快核实订单。",
    intent: "订单进度", sentiment: "焦急", steps: ["核实物流节点"], reply: "您好，我来帮您核实进度。",
    cautions: [], source: "local"
  } }));
  await page.goto("/workbench");
  await page.getByRole("navigation").getByRole("button", { name: "客服待办" }).click();
  const first = page.getByRole("button", { name: /物流停滞/ });
  const second = page.getByRole("button", { name: /退货地址确认/ });
  await expect(first).toContainText("已等 16 分钟 · 超时");
  await expect(first).toContainText("1 未读");
  await page.getByLabel("筛选工单").selectOption("urgent");
  await expect(second).toHaveCount(0);
  await page.getByLabel("筛选工单").selectOption("all");
  await expect(second).toBeVisible();
  await page.getByLabel("搜索工单").fill("SF20260501");
  await expect(first).toHaveCount(0);
  await page.getByLabel("搜索工单").clear();
  await first.click();
  await expect(first).not.toContainText("未读");
  await page.getByLabel("人工回复").fill("我来帮您核实物流进度。");
  await page.getByLabel("退款原因").fill("包裹延误");
  const notes = page.getByRole("button", { name: /内部备注/ });
  await notes.click();
  await page.getByLabel("备注内容").fill("等承运方回电");
  await second.click();
  await expect(page.getByLabel("人工回复")).toHaveValue("");
  await expect(page.getByLabel("退款原因")).toHaveValue("");
  await expect(first).toContainText("草稿");
  await expect(second).not.toContainText("未读");
  await first.click();
  await expect(page.getByLabel("人工回复")).toHaveValue("我来帮您核实物流进度。");
  await expect(page.getByLabel("退款原因")).toHaveValue("包裹延误");
  await notes.click();
  await expect(page.getByLabel("备注内容")).toHaveValue("等承运方回电");
  expect(read).toEqual([10, 11]);
  await expect(page.getByText("客户希望尽快核实订单。")).toBeVisible();
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await page.getByRole("region", { name: "工单协作" }).scrollIntoViewIfNeeded();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
    if (process.env.QUEUE_PREVIEW) await page.screenshot({ path: `../output/queue-${width}.png`, fullPage: true });
  }
});
