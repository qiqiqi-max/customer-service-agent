import type { Page, APIRequestContext } from "@playwright/test";

export const manager = { id: "test-manager", accounts: ["100000"], can_manage: true,
  can_approve_refunds: true, can_review_faq: true, must_change: false };

export async function mockSession(page: Page, token = "current-test-key") {
  await page.addInitScript(value => sessionStorage.setItem("csa.staffSession", value), token);
  await page.route("**/api/auth/me", route => route.fulfill({ json: manager }));
}

export const browserPassword = "browser-login-password";
export async function signIn(page: Page, username = "browser-staff", password = browserPassword) {
  await page.goto("/workbench");
  await page.getByLabel("员工账号").fill(username);
  await page.getByLabel("密码", { exact: true }).fill(password);
  await page.getByRole("button", { name: "登录", exact: true }).click();
}

export async function sessionHeaders(request: APIRequestContext, username = "browser-staff", temporary?: string) {
  const result = await request.post("/api/auth/login", { data: { username, password: temporary || browserPassword } });
  let token = (await result.json()).token;
  if (temporary) {
    const change = await request.post("/api/auth/password", {
      headers: { "X-Staff-Session": token }, data: { current_password: temporary, new_password: browserPassword }
    });
    token = (await change.json()).token;
  }
  if (!token) throw new Error("Test login failed");
  return { "X-Staff-Session": token };
}
