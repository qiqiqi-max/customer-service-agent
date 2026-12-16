import { expect, test, type Page } from "@playwright/test";
import { readFile } from "node:fs/promises";
import { mockSession } from "./staff";

const time = Math.floor(Date.now() / 1000);
const title = "耳机有杂音可以退吗？";
const answer = "可以退货，请在订单详情页提交申请。";

async function openResolvedReview(page: Page, canExport: boolean) {
  await page.route(url => url.pathname.startsWith("/api/"), route => route.abort());
  await mockSession(page);
  await page.route("**/health", route => route.fulfill({ json: { status: "ok" } }));
  await page.route("**/api/products", route => route.fulfill({ json: { products: [] } }));
  await page.route("**/api/conversations?*", route => route.fulfill({ json: { conversations: [], total: 0 } }));
  const ticket = {
    id: "sample", status: "assigned", title, account_id: "客户 6100", assignee_id: "小林",
    order_id: "SF20260600", priority: "normal", has_more: false, review_pending: 0,
    messages: [
      { id: 8, source: "customer", content: title, created_at: time - 30 },
      { id: 9, source: "agent", content: answer, created_at: time }
    ]
  };
  await page.route("**/api/support/tickets?*", route => route.fulfill({ json: { tickets: [ticket], staff_id: "小林" } }));
  await page.route("**/tickets/sample/messages?*", route => route.fulfill({ json: {
    ...ticket, messages: route.request().url().includes("after_id") ? [] : ticket.messages
  } }));
  await page.route("**/tickets/sample/ai-review?*", route => route.fulfill({ json: {
    can_review: true, can_export: canExport, has_more: false,
    items: [{
      message_id: 9, created_at: time, question: title, answer,
      evidence: { sources: [], tools: [], retrieval: "unknown" },
      feedback: {
        verdict: "resolved", reason: null, comment: "", author_id: "小林", updated_at: time, revision: 3
      }
    }]
  } }));
  await page.goto("/workbench");
  await page.getByRole("navigation").getByRole("button", { name: "客服待办" }).click();
  await page.getByRole("button", { name: /耳机有杂音/ }).click();
  const panel = page.getByRole("region", { name: "AI 回复复核" });
  await panel.getByRole("button", { name: /AI 回复复核/ }).click();
  await expect(panel).toContainText("已处理");
  return panel;
}

test("reviewer downloads one masked sample after rewriting and confirming it", async ({ page }) => {
  const panel = await openResolvedReview(page, true);
  let previews = 0;
  let previewBody: unknown;
  let sampleBody: Record<string, string | number> | undefined;
  await page.route("**/tickets/sample/ai-review/9/sample-preview", route => {
    previews++;
    previewBody = route.request().postDataJSON();
    return route.fulfill({ json: {
      question: "我买的耳机有杂音，[已脱敏] 能退吗？",
      correction: "先确认故障是否属于质量问题，再说明退货流程。"
    } });
  });
  await page.route("**/tickets/sample/ai-review/9/sample", route => {
    sampleBody = route.request().postDataJSON();
    return route.fulfill({ json: { version: 1, samples: [{
      question: sampleBody!.question,
      required: sampleBody!.required,
      forbidden: sampleBody!.forbidden
    }] } });
  });
  expect(previews).toBe(0);
  await panel.getByRole("button", { name: "生成评测样本" }).click();
  const questionField = panel.getByLabel(/客户问题（可改写）/);
  const requiredField = panel.getByLabel(/必含片段/);
  const forbiddenField = panel.getByLabel(/禁用片段/);
  const confirm = panel.getByLabel(/已核对无个人信息/);
  const downloadButton = panel.getByRole("button", { name: "下载评测样本" });
  await expect(questionField).toHaveValue("我买的耳机有杂音，[已脱敏] 能退吗？");
  await expect(panel).toContainText("[已脱敏] 等脱敏占位需改写");
  await expect(panel).toContainText("仅用于本地评测");
  await expect(panel.getByText("先确认故障是否属于质量问题，再说明退货流程。")).toBeVisible();
  expect(previewBody).toEqual({ revision: 3 });
  expect(previews).toBe(1);

  await confirm.check();
  await expect(downloadButton).toBeDisabled();
  await expect(panel.getByText(/内容仍包含 \[已脱敏\]/)).toBeVisible();

  await questionField.fill("我买的耳机有杂音，想申请退货，应该怎么操作？");
  await expect(confirm).not.toBeChecked();
  await expect(downloadButton).toBeDisabled();
  await requiredField.fill("先确认故障");
  await forbiddenField.fill("先 确认");
  await confirm.check();
  await expect(downloadButton).toBeDisabled();

  await forbiddenField.fill("包邮");
  await expect(confirm).not.toBeChecked();
  await confirm.check();
  await expect(downloadButton).toBeEnabled();

  const [download] = await Promise.all([page.waitForEvent("download"), downloadButton.click()]);
  expect(download.suggestedFilename()).toBe("ai-review-sample.json");
  expect(sampleBody).toEqual({
    revision: 3,
    question: "我买的耳机有杂音，想申请退货，应该怎么操作？",
    required: "先确认故障",
    forbidden: "包邮"
  });
  const file = JSON.parse(await readFile((await download.path())!, "utf8"));
  expect(file).toEqual({ version: 1, samples: [{
    question: "我买的耳机有杂音，想申请退货，应该怎么操作？",
    required: "先确认故障",
    forbidden: "包邮"
  }] });

  await page.setViewportSize({ width: 390, height: 900 });
  await panel.scrollIntoViewIfNeeded();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  expect(await panel.evaluate(el => el.scrollWidth <= el.clientWidth)).toBeTruthy();
});

test("staff without export permission cannot create an evaluation sample", async ({ page }) => {
  const panel = await openResolvedReview(page, false);
  let requests = 0;
  await page.route("**/tickets/sample/ai-review/9/sample-preview", route => {
    requests++;
    return route.fulfill({ json: { question: title, correction: "说明退货流程。" } });
  });
  await expect(panel.getByRole("button", { name: "生成评测样本" })).toHaveCount(0);
  expect(requests).toBe(0);
});
