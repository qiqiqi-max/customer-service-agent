import { mockSession } from "./staff";
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";

const staffPath = "/api/admin/staff";
const importPath = "/api/admin/business/import";
const existing = { id: "agent-a", role: "agent", accounts: ["100000"], enabled: true };

test.beforeEach(async ({ page }) => {
  await page.route(url => url.pathname.startsWith("/api/"), route => route.abort());
  await mockSession(page);
  await page.route("**/health", route => route.fulfill({ json: { status: "ok" } }));
  await page.route("**/api/products", route => route.fulfill({ json: { products: [] } }));
  await page.route("**/api/conversations?*", route => route.fulfill({ json: { conversations: [], total: 0 } }));
});

async function openManagement(page: Page) {
  await page.getByRole("navigation").getByRole("button", { name: "员工与业务管理" }).click();
}

test("the server's 403 hides staff and import controls", async ({ page }) => {
  await page.route(url => url.pathname === staffPath, route => {
    expect(route.request().method()).toBe("GET");
    expect(route.request().headers()["x-staff-session"]).toBe("current-test-key");
    return route.fulfill({ status: 403, json: { detail: { code: "AdminRequired" } } });
  });
  await page.goto("/");
  await openManagement(page);
  await expect(page.getByRole("alert")).toContainText("需要管理员权限");
  await expect(page.getByRole("button", { name: "创建员工" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "导入数据" })).toHaveCount(0);
});

test("an unexpected successful response does not unlock management", async ({ page }) => {
  let malformedEntries = false;
  await page.route(url => url.pathname === staffPath, route => malformedEntries
    ? route.fulfill({ json: { staff: [null] } })
    : route.fulfill({ contentType: "text/html", body: "<html><body>Unexpected page</body></html>" }));
  await page.goto("/");
  await openManagement(page);
  await expect(page.getByRole("alert")).toContainText("服务未返回有效的员工列表");
  malformedEntries = true;
  await page.getByRole("button", { name: "重试" }).click();
  await expect(page.getByRole("alert")).toContainText("服务未返回有效的员工列表");
  await expect(page.getByRole("button", { name: "创建员工" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "导入数据" })).toHaveCount(0);
});

test("editing an employee preserves punctuation within opaque account IDs", async ({ page }) => {
  let employee = { ...existing, accounts: ["alpha,beta", "gamma\ndelta"] };
  await page.route(url => url.pathname === staffPath, route => route.fulfill({ json: { staff: [employee] } }));
  await page.route(url => url.pathname === staffPath + "/agent-a", route => {
    const changes = route.request().postDataJSON();
    expect(changes).toEqual({ role: "supervisor", accounts: ["alpha,beta", "gamma\ndelta", "another，account"] });
    employee = { ...employee, ...changes };
    return route.fulfill({ json: { staff: employee } });
  });
  await page.goto("/");
  await openManagement(page);
  const row = page.getByRole("listitem").filter({ hasText: "agent-a" });
  await row.getByRole("button", { name: "编辑" }).click();
  const accounts = row.getByLabel("客户账号范围");
  expect(JSON.parse(await accounts.inputValue())).toEqual(["alpha,beta", "gamma\ndelta"]);
  await accounts.fill(JSON.stringify(["alpha,beta", "gamma\ndelta", "another，account"]));
  await row.getByLabel("角色").selectOption("supervisor");
  await row.getByRole("button", { name: "保存权限" }).click();
  await expect(row).toContainText("another，account");
});

test("an admin manages an individual employee and sees only the current key", async ({ page }) => {
  let employee = { id: "agent-new", role: "supervisor", accounts: ["200000", "300000"], enabled: true };
  let created = false;
  await page.route(url => url.pathname === staffPath, route => {
    if (route.request().method() === "GET") {
      return route.fulfill({ json: { staff: created ? [existing, employee] : [existing] } });
    }
    expect(route.request().method()).toBe("POST");
    expect(route.request().postDataJSON()).toEqual({
      id: "agent-new", role: "supervisor", accounts: ["200000", "300000"]
    });
    created = true;
    return route.fulfill({ json: { staff: employee, temporary_password: "created-test-key" } });
  });
  await page.route(url => url.pathname === staffPath + "/agent-new", route => {
    expect(route.request().method()).toBe("PATCH");
    const data = route.request().postDataJSON();
    if ("enabled" in data) {
      expect(data).toEqual({ enabled: !employee.enabled });
    } else {
      expect(data).toEqual({ role: "agent", accounts: ["400000"] });
    }
    employee = { ...employee, ...data };
    return route.fulfill({ json: { staff: employee } });
  });
  await page.route(url => url.pathname === staffPath + "/agent-new/reset-password", route => {
    expect(route.request().method()).toBe("POST");
    return route.fulfill({ json: { staff: employee, temporary_password: "rotated-test-key" } });
  });

  await page.goto("/");
  await openManagement(page);
  await expect(page.getByRole("listitem").filter({ hasText: "agent-a" })).toContainText("100000");
  const create = page.getByRole("region", { name: "新增员工" });
  await create.getByLabel("员工账号").fill("agent-new");
  await create.getByLabel("角色").selectOption("supervisor");
  await create.getByLabel("客户账号范围").fill("200000, 300000\n200000");
  await create.getByRole("button", { name: "创建员工" }).click();
  await expect(page.getByText("created-test-key", { exact: true })).toBeVisible();

  const row = page.getByRole("listitem").filter({ hasText: "agent-new" });
  await expect(row).toContainText("主管");
  await row.getByRole("button", { name: "编辑" }).click();
  await row.getByLabel("角色").selectOption("agent");
  await row.getByLabel("客户账号范围").fill("400000");
  await row.getByRole("button", { name: "保存权限" }).click();
  await expect(row).toContainText("400000");
  await expect(page.getByText("created-test-key", { exact: true })).toHaveCount(0);
  await row.getByRole("button", { name: "停用", exact: true }).click();
  await expect(row).toContainText("已停用");
  await row.getByRole("button", { name: "启用", exact: true }).click();
  await expect(row).toContainText("已启用");

  await row.getByRole("button", { name: "重置密码", exact: true }).click();
  await row.getByRole("button", { name: "确认重置" }).click();
  await expect(page.getByText("rotated-test-key", { exact: true })).toBeVisible();
  await expect(page.getByRole("region", { name: "员工临时密码" })).toBeFocused();
  expect(await page.evaluate(() => ({
    local: { ...localStorage }, session: { ...sessionStorage }
  }))).toEqual({ local: {}, session: { "csa.staffSession": "current-test-key" } });

  await page.getByRole("navigation").getByRole("button", { name: "客户接待" }).click();
  await openManagement(page);
  await expect(row).toBeVisible();
  await expect(page.getByText("rotated-test-key", { exact: true })).toHaveCount(0);
});

test("a new 403 during an update revokes all management controls and clears the displayed key", async ({ page }) => {
  await page.route(url => url.pathname === staffPath, route => route.fulfill({ json: { staff: [existing] } }));
  await page.route(url => url.pathname === staffPath + "/agent-a/reset-password", route =>
    route.fulfill({ json: { staff: existing, temporary_password: "temporary-test-key" } }));
  await page.route(url => url.pathname === staffPath + "/agent-a", route =>
    route.fulfill({ status: 403, json: { detail: { code: "AdminRequired" } } }));
  await page.goto("/");
  await openManagement(page);
  await page.getByRole("button", { name: "重置密码", exact: true }).click();
  await page.getByRole("button", { name: "确认重置" }).click();
  await expect(page.getByText("temporary-test-key", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "停用", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("需要管理员权限");
  await expect(page.getByText("temporary-test-key", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "导入数据" })).toHaveCount(0);
});

test("an admin imports pasted JSON or a JSON file and sees the server counts", async ({ page }) => {
  const filePayload = {
    products: [{ language: "zh", name: "示例礼盒", description: "示例", cover_image: "https://example.com/box.png" }],
    tracking_events: [{
      tracking_number: "TRK-02", event_time: "2026-12-06T09:30:00+08:00",
      status: "已揽收", location: "上海", description: "快递已揽收"
    }]
  };
  const pastePayload = { orders: [{ order_id: "ORDER-03", account_id: "100000", status: "shipped",
    product_name: "示例礼盒", tracking_number: "TRK-02" }] };
  const products = [{ name: "原有商品", description: "货架商品", cover_image: "" }];
  await page.route("**/api/products", route => route.fulfill({ json: { products } }));
  await page.route(url => url.pathname === staffPath, route => route.fulfill({ json: { staff: [] } }));
  const imports: unknown[] = [];
  await page.route(url => url.pathname === importPath, route => {
    expect(route.request().method()).toBe("POST");
    imports.push(route.request().postDataJSON());
    if (imports.length === 2) products.push(...filePayload.products);
    return route.fulfill({ json: imports.length === 1
      ? { products: 0, orders: 1, tracking_events: 0 }
      : { products: 1, orders: 0, tracking_events: 1 } });
  });

  await page.goto("/");
  const shelf = page.getByRole("navigation").getByRole("button", { name: "商品货架" });
  await shelf.click();
  const existingProduct = page.getByRole("checkbox", { name: /原有商品/ });
  await existingProduct.uncheck();
  await openManagement(page);
  const panel = page.getByRole("region", { name: "业务数据导入" });
  await panel.getByText("查看 JSON 示例").click();
  await expect(panel.locator("pre")).toContainText('"tracking_events"');
  await panel.getByRole("textbox", { name: "JSON 数据" }).fill("{");
  await panel.getByRole("button", { name: "导入数据" }).click();
  await expect(panel.getByRole("alert")).toContainText("JSON 格式无效");
  expect(imports).toHaveLength(0);

  await panel.getByRole("textbox", { name: "JSON 数据" }).fill(JSON.stringify(pastePayload));
  await panel.getByRole("button", { name: "导入数据" }).click();
  await expect(panel.getByRole("status")).toContainText("商品 0 条，订单 1 条，物流事件 0 条");

  await panel.getByLabel("选择 JSON 文件").setInputFiles({
    name: "business.json", mimeType: "application/json", buffer: Buffer.from(JSON.stringify(filePayload))
  });
  await expect(panel.getByRole("textbox", { name: "JSON 数据" })).toHaveValue(JSON.stringify(filePayload));
  await panel.getByRole("button", { name: "导入数据" }).click();
  await expect(panel.getByRole("status")).toContainText("商品 1 条，订单 0 条，物流事件 1 条");
  expect(imports).toEqual([pastePayload, filePayload]);

  await shelf.click();
  await expect(page.getByRole("checkbox", { name: /示例礼盒/ })).toBeChecked();
  await expect(existingProduct).not.toBeChecked();
});
