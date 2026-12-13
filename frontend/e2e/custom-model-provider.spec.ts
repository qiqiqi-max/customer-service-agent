import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";

const baseUrl = "https://provider.example.com/openai/v1";
const secondUrl = "https://gateway.example.com/v1";

async function openSettings(page: Page, baseUrls: string[]) {
  await page.route("**/health", route => route.fulfill({ json: { status: "ok" } }));
  await page.route("**/api/products", route => route.fulfill({ json: { products: [] } }));
  await page.route("**/api/conversations?*", route => route.fulfill({ json: { conversations: [], total: 0 } }));
  await page.route("**/api/llm/providers", route => route.fulfill({ json: {
    default_provider: "deepseek",
    providers: [
      { id: "deepseek", label: "DeepSeek", default_model: "deepseek-chat" },
      { id: "custom", label: "\u81ea\u5b9a\u4e49\u670d\u52a1\u5546", default_model: "", base_urls: baseUrls },
    ],
  } }));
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
  await address.selectOption(baseUrl);
  await page.getByLabel("\u6a21\u578b ID", { exact: true }).fill("vendor/model-1");
  const apiKey = page.getByLabel("\u5927\u6a21\u578b API Key");
  await apiKey.fill("demo-test-key");
  await page.getByRole("button", { name: "\u6d4b\u8bd5\u8fde\u63a5" }).click();
  await expect(page.getByRole("status")).toContainText("\u8fde\u63a5\u6210\u529f");
  await page.getByRole("button", { name: "\u4fdd\u5b58\u5e76\u4f7f\u7528" }).click();
  await page.reload();
  await page.getByRole("navigation").getByRole("button", { name: "\u63a5\u5165\u914d\u7f6e" }).click();
  await expect(address).toHaveValue(baseUrl);
  await expect(apiKey).toHaveAttribute("type", "password");
  await address.selectOption(secondUrl);
  await expect(apiKey).toHaveValue("");
  await page.getByRole("button", { name: "\u6062\u590d\u670d\u52a1\u7aef\u914d\u7f6e" }).click();
  await expect(page.getByLabel("\u6a21\u578b\u670d\u52a1\u5546")).toHaveValue("deepseek");
  await expect(address).toHaveCount(0);
});

test("without admin configuration the custom option explains why it cannot be used", async ({ page }) => {
  await openSettings(page, []);
  await expect(page.getByLabel("API Base URL")).toBeDisabled();
  await expect(page.getByText(/CUSTOM_LLM_BASE_URLS/)).toBeVisible();
  await expect(page.getByRole("button", { name: "\u6d4b\u8bd5\u8fde\u63a5" })).toBeDisabled();
  await expect(page.getByRole("button", { name: "\u4fdd\u5b58\u5e76\u4f7f\u7528" })).toBeDisabled();
});
