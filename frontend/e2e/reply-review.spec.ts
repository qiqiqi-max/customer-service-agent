import { expect, test } from "@playwright/test";
import { mockSession } from "./staff";

test("AI review is lazy, handles stale edits and shows only recorded evidence", async ({ page }) => {
  await page.route(url => url.pathname.startsWith("/api/"), route => route.abort());
  await mockSession(page);
  await page.route("**/health", route => route.fulfill({ json: { status: "ok" } }));
  await page.route("**/api/products", route => route.fulfill({ json: { products: [] } }));
  await page.route("**/api/conversations?*", route => route.fulfill({ json: { conversations: [], total: 0 } }));
  const time = Math.floor(Date.now() / 1000);
  const title = "退货运费由谁承担？";
  const answer = "退货运费由买家承担。";
  const ticket = {
    id: "review", status: "assigned", title, account_id: "客户 6100", assignee_id: "小林",
    order_id: "SF20260500", priority: "normal", has_more: false, review_pending: 1,
    messages: [
      { id: 5, source: "customer", content: title, created_at: time - 30 },
      { id: 6, source: "agent", content: answer, created_at: time }
    ]
  };
  await page.route("**/api/support/tickets?*", route => route.fulfill({ json: { tickets: [ticket], staff_id: "小林" } }));
  await page.route("**/tickets/review/messages?*", route => route.fulfill({ json: {
    ...ticket, messages: route.request().url().includes("after_id") ? [] : ticket.messages
  } }));
  await page.route("**/tickets/review/assist", route => route.fulfill({ json: {
    message_id: 6, summary: "客户咨询退货运费，需核实退货原因及运费险。", intent: "退货咨询", sentiment: "平静",
    steps: ["询问退货原因", "核实订单是否包含运费险"], cautions: ["避免直接承诺运费承担方。"],
    reply: "您好，方便说明一下退货原因吗？我来核实运费安排。", source: "local"
  } }));
  let reads = 0;
  let changed = false;
  await page.route("**/tickets/review/ai-review?*", route => {
    reads++;
    const old = route.request().url().includes("before_id=6");
    return route.fulfill({ json: {
      can_review: true, has_more: !old,
      items: [old ? {
        message_id: 2, created_at: time - 60, question: "在哪里申请退货？", answer: "请在订单详情页申请。",
        feedback: null, evidence: { sources: [], tools: [], retrieval: "unknown" }
      } : {
        message_id: 6, created_at: time, question: title, answer,
        evidence: { sources: [{ kind: "faq", title: "退货运费规则",
          excerpt: "因质量问题退货，商家承担运费。其他原因需结合运费险和商品页面说明核实。" }],
          tools: [{ name: "订单查询", state: "result" }], retrieval: "hit" },
        feedback: { verdict: "needs_fix", reason: "knowledge", author_id: "小林", updated_at: time, revision: 1,
          comment: changed ? "同事已更新修正建议" : "运费取决于退货原因，请先核对商品是否存在质量问题。" }
      }]
    } });
  });
  await page.route("**/tickets/review/ai-review/6", route => {
    changed = true;
    return route.fulfill({ status: 409, json: { detail: "这条复核已被更新，请刷新后核对。" } });
  });
  await page.goto("/workbench");
  await page.getByRole("navigation").getByRole("button", { name: "客服待办" }).click();
  await page.getByRole("button", { name: /退货运费由谁承担/ }).click();
  const panel = page.getByRole("region", { name: "AI 回复复核" });
  await expect(panel).toBeVisible();
  expect(reads).toBe(0);
  await panel.getByRole("button", { name: /AI 回复复核/ }).click();
  await expect(panel).toContainText("因质量问题退货");
  await expect(page.getByText("交接摘要")).toBeVisible();
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await panel.scrollIntoViewIfNeeded();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
    expect(await panel.evaluate(el => el.scrollWidth <= el.clientWidth)).toBeTruthy();
    if (process.env.REVIEW_PREVIEW) await page.screenshot({ path: `../output/review-${width}.png` });
  }
  await panel.getByLabel("较早一条").click();
  await expect(panel).toContainText("暂无知识检索记录");
  await expect(panel).not.toContainText("退货运费规则");
  await panel.getByLabel("较新一条").click();
  await panel.getByRole("button", { name: "标记已处理" }).click();
  await expect(panel.getByRole("alert")).toContainText("已被更新");
  await panel.getByRole("button", { name: "重新加载" }).click();
  await expect(panel).toContainText("同事已更新修正建议");
});
