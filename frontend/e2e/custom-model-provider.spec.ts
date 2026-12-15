import { mockSession } from "./staff";
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";

const baseUrl = "https://provider.example.com/openai/v1";
const secondUrl = "https://gateway.example.com/v1";

async function openSettings(page: Page, baseUrls: string[], manual = false) {
  await mockSession(page);
  let active: object | null = null;
  await page.route("**/api/llm/config", route => {
    const headers = route.request().headers();
    expect(headers["x-staff-session"]).toBe("current-test-key");
    active = route.request().method() === "DELETE" ? null
      : { provider: "custom", model: headers["x-llm-model"], baseUrl: headers["x-llm-base-url"] };
    return route.fulfill({ json: { active } });
  });
  await page.route("**/health", route => route.fulfill({ json: { status: "ok" } }));
  await page.route("**/api/products", route => route.fulfill({ json: { products: [] } }));
  await page.route("**/api/conversations?*", route => route.fulfill({ json: { conversations: [], total: 0 } }));
  await page.route("**/api/llm/providers", route => {
    return route.fulfill({ json: {
      active, default_provider: "deepseek",
      providers: [
        { id: "deepseek", label: "DeepSeek", default_model: "deepseek-chat" },
        { id: "custom", label: "自定义服务商", default_model: "", base_urls: baseUrls, allow_manual_url: manual },
      ],
    } });
  });
  await page.goto("/workbench");
  await page.getByRole("navigation").getByRole("button", { name: "\u63a5\u5165\u914d\u7f6e" }).click();
  await page.getByLabel("\u6a21\u578b\u670d\u52a1\u5546").selectOption("custom");
}

test("a custom provider can be tested, saved and restored in the same tab", async ({ page }) => {
  await page.route("**/api/llm/test", route => {
    const headers = route.request().headers();
    expect(headers["x-llm-provider"]).toBe("custom");
    expect(headers["x-llm-base-url"]).toBe(baseUrl);
    expect(headers["x-llm-model"]).toBe("vendor/model-1");
    expect(headers["x-llm-api-key"]).toBe("demo-test-key");
    return route.fulfill({ json: { status: "connected", provider: "custom", model: "vendor/model-1", latency_ms: 10 } });
  });
  await openSettings(page, [baseUrl, secondUrl]);
  const address = page.getByLabel("API Base URL");
  await address.fill("https://other.example.com/v1");
  await expect(page.getByText(/该地址未获允许/)).toBeVisible();
  await expect(page.getByRole("button", { name: "测试连接" })).toBeDisabled();
  await address.fill(baseUrl);
  await page.getByLabel("\u6a21\u578b ID", { exact: true }).fill("vendor/model-1");
  const apiKey = page.getByLabel("\u5927\u6a21\u578b API Key");
  await apiKey.fill("demo-test-key");
  await page.getByRole("button", { name: "\u6d4b\u8bd5\u8fde\u63a5" }).click();
  await expect(page.getByRole("status")).toContainText("\u8fde\u63a5\u6210\u529f");
  await page.getByRole("button", { name: "\u4fdd\u5b58\u5e76\u4f7f\u7528" }).click();
  await expect(page.getByText("已启用", { exact: true })).toBeVisible();
  await expect(page.getByLabel("大模型 API Key")).toHaveValue("");
  expect(await page.evaluate(() => JSON.stringify(sessionStorage))).not.toContain("demo-test-key");
  await page.reload();
  await page.getByRole("navigation").getByRole("button", { name: "\u63a5\u5165\u914d\u7f6e" }).click();
  await expect(address).toHaveValue(baseUrl);
  await expect(apiKey).toHaveAttribute("type", "password");
  await apiKey.fill("different-key");
  await address.fill(secondUrl);
  await expect(apiKey).toHaveValue("");
  page.once("dialog", dialog => dialog.accept());
  await page.getByRole("button", { name: "\u6062\u590d\u670d\u52a1\u7aef\u914d\u7f6e" }).click();
  await expect(page.getByLabel("\u6a21\u578b\u670d\u52a1\u5546")).toHaveValue("deepseek");
  await expect(address).toHaveCount(0);
});

test("without admin configuration the custom option explains why it cannot be used", async ({ page }) => {
  await openSettings(page, []);
  await page.getByLabel("API Base URL").fill(baseUrl);
  await expect(page.getByText(/CUSTOM_LLM_BASE_URLS/)).toBeVisible();
  await expect(page.getByRole("button", { name: "\u6d4b\u8bd5\u8fde\u63a5" })).toBeDisabled();
  await expect(page.getByRole("button", { name: "\u4fdd\u5b58\u5e76\u4f7f\u7528" })).toBeDisabled();
});

test("admin can save a normalized manual endpoint", async ({ page }) => {
  await openSettings(page, [], true);
  const address = page.getByLabel("API Base URL");
  const testButton = page.getByRole("button", { name: "测试连接" });
  await address.fill(baseUrl + "/chat/completions/");
  await expect(testButton).toBeEnabled();
  await expect(address).toHaveValue(baseUrl + "/chat/completions/");
  await address.fill("https://localhost/v1");
  await expect(testButton).toBeDisabled();
  await address.fill("https://PROVIDER.example.com:443/openai/v1/chat/completions/");
  await page.getByLabel("模型 ID", { exact: true }).fill("vendor/model-1");
  await page.getByLabel("大模型 API Key").fill("demo-test-key");
  await page.route("**/api/llm/test", route => {
    expect(route.request().headers()["x-llm-base-url"]).toBe(baseUrl);
    expect(route.request().headers()["x-staff-session"]).toBe("current-test-key");
    return route.fulfill({ json: { status: "connected", provider: "custom", model: "vendor/model-1", latency_ms: 10 } });
  });
  await testButton.click();
  await expect(page.getByText(/连接成功/)).toBeVisible();
  await page.getByRole("button", { name: "保存并使用" }).click();
  await expect(page.getByText("已启用", { exact: true })).toBeVisible();
  await expect(page.getByLabel("大模型 API Key")).toHaveValue("");
  expect(await page.evaluate(() => JSON.stringify(sessionStorage))).not.toContain("demo-test-key");
  await page.reload();
  await page.getByRole("navigation").getByRole("button", { name: "接入配置" }).click();
  await expect(address).toHaveValue(baseUrl);
  await expect(page.getByText("已启用", { exact: true })).toBeVisible();
});
