export type ModelProvider = "volcengine" | "deepseek" | "zhipu";

export type ModelConnection = {
  provider: ModelProvider;
  model: string;
  apiKey: string;
};

export type ModelProviderCatalog = {
  default_provider: ModelProvider;
  providers: Array<{ id: ModelProvider; label: string; default_model: string }>;
};

export type ModelTestResult = {
  status: "connected";
  provider: ModelProvider;
  model: string;
  latency_ms: number;
};

const STORAGE_KEY = "csa.modelConnection";

export function validateModelConnection(value: ModelConnection): ModelConnection {
  const normalized = { provider: value.provider, model: value.model.trim(), apiKey: value.apiKey.trim() };
  if (!["volcengine", "deepseek", "zhipu"].includes(normalized.provider)) {
    throw new Error("请选择支持的模型服务商。");
  }
  if (!/^[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}$/.test(normalized.model)) {
    throw new Error("请填写有效的模型或接入点 ID。");
  }
  if (!/^[\x21-\x7e]{1,4096}$/.test(normalized.apiKey)) {
    throw new Error("请填写有效的模型 API Key，不能包含空白或控制字符。");
  }
  return normalized;
}

export function loadModelConnection(): ModelConnection | null {
  try {
    const raw = window.sessionStorage.getItem(STORAGE_KEY);
    return raw ? validateModelConnection(JSON.parse(raw)) : null;
  } catch {
    return null;
  }
}

export function saveModelConnection(value: ModelConnection): ModelConnection {
  const normalized = validateModelConnection(value);
  try {
    window.sessionStorage.setItem(STORAGE_KEY, JSON.stringify(normalized));
  } catch {
    throw new Error("浏览器无法保存配置，请允许当前页面使用会话存储后重试。");
  }
  return normalized;
}

export function clearModelConnection(): void {
  try {
    window.sessionStorage.removeItem(STORAGE_KEY);
  } catch {
    throw new Error("浏览器无法清除配置，请关闭当前标签页后重新打开。");
  }
}
