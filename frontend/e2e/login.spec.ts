import { test, expect } from "@playwright/test";
import { manager, signIn } from "./staff";

test("employee signs in, changes an initial password and uses the shared model without secrets", async ({ page }) => {
  const agent = { ...manager, id: "employee", can_manage: false, can_approve_refunds: false, can_review_faq: false };
  await page.route("**/health", r => r.fulfill({ json: { status: "ok" } }));
  await page.route("**/api/conversations?*", r => r.fulfill({ json: { conversations: [], total: 0 } }));
  await page.route("**/api/products", r => r.fulfill({ json: { products: [] } }));
  await page.route("**/api/auth/login", r => r.fulfill({ json: { token: "initial", staff: { ...agent, must_change: true } } }));
  await page.route("**/api/auth/password", r => r.fulfill({ json: { token: "changed", staff: agent } }));
  await page.route("**/api/auth/me", r => r.fulfill({ json: agent }));
  await page.route("**/api/auth/logout", r => r.fulfill({ json: { ok: true } }));
  await page.route("**/api/chat", r => {
    const headers = r.request().headers();
    expect(headers["x-staff-session"]).toBe("changed");
    expect(Object.keys(headers).filter(key => key.startsWith("x-llm-") || key === "x-api-key")).toEqual([]);
    return r.fulfill({ json: { answer: "团队回复", conversation_id: "conversation" } });
  });
  await signIn(page, "employee", "temporary-password");
  await page.getByLabel("临时密码", { exact: true }).fill("temporary-password");
  await page.getByLabel("新密码", { exact: true }).fill("new-password-123");
  await page.getByLabel("确认新密码").fill("new-password-123");
  await page.getByRole("button", { name: "保存新密码" }).click();
  await expect(page.getByRole("navigation")).toBeVisible();
  await page.reload();
  await expect(page.getByRole("navigation")).toBeVisible();
  await expect(page.getByRole("button", { name: /员工与业务管理|接入配置/ })).toHaveCount(0);
  await page.getByPlaceholder("输入客户消息…").fill("你好");
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await expect(page.getByText("团队回复", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "退出登录" }).click();
  await expect(page.getByLabel("员工账号")).toBeVisible();
  expect(await page.evaluate(() => sessionStorage.getItem("csa.staffSession"))).toBeNull();
});
