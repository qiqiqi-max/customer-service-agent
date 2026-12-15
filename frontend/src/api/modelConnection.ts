export type ModelProvider = "volcengine" | "deepseek" | "zhipu" | "custom";

export type ModelConnection = {
  provider: ModelProvider;
  model: string;
  apiKey: string;
  baseUrl?: string;
};

export type ModelProviderCatalog = {
  default_provider: ModelProvider;
  active?: Omit<ModelConnection, "apiKey"> | null;
  config_error?: string;
  providers: Array<{ id: ModelProvider; label: string; default_model: string; base_urls?: string[]; allow_manual_url?: boolean }>;
};

export type ModelTestResult = {
  status: "connected";
  provider: ModelProvider;
  model: string;
  latency_ms: number;
};

export function normalizeBaseUrl(value: string): string | null {
  const raw = value.trim();
  const match = /^https:\/\/([a-z0-9.-]+)(?::([1-9]\d{0,4}))?((?:\/[a-z0-9._~-]+)*)\/*$/i.exec(raw);
  if (!match || raw.length > 512) return null;
  const host = match[1].toLowerCase();
  const port = match[2];
  const path = match[3];
  if (host.length > 253 || !/\.[a-z][a-z0-9-]*$/.test(host)
    || host.split(".").some(part => !/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(part))
    || /\.(localhost|local|internal|lan|home)$/.test(host) || Number(port) > 65535
    || path.split("/").some(part => part === "." || part === "..")) return null;
  return "https://" + host + (port && port !== "443" ? ":" + port : "") + path.replace(/\/chat\/completions$/, "");
}

export function validateModelConnection(value: ModelConnection): ModelConnection {
  const normalized = { provider: value.provider, model: value.model.trim(), apiKey: value.apiKey.trim() };
  if (!["volcengine", "deepseek", "zhipu", "custom"].includes(normalized.provider)) {
    throw new Error("请选择支持的模型服务商。");
  }
  if (!/^[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}$/.test(normalized.model)) {
    throw new Error("请填写有效的模型或接入点 ID。");
  }
  if (!/^[\x21-\x7e]{1,4096}$/.test(normalized.apiKey)) {
    throw new Error("请填写有效的模型 API Key，不能包含空白或控制字符。");
  }
  if (normalized.provider === "custom") {
    const baseUrl = normalizeBaseUrl(value.baseUrl ?? "");
    if (!baseUrl) throw new Error("请填写公网 HTTPS 地址，不能包含密钥、查询参数或片段。");
    return { ...normalized, baseUrl };
  }
  return normalized;
}
