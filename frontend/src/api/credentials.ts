const SESSION = "csa.staffSession";
const CUSTOMER_KEY = "csa.customerKey";

export type Staff = {
  id: string;
  accounts: string[];
  can_manage: boolean;
  can_approve_refunds: boolean;
  can_review_faq: boolean;
  must_change: boolean;
};
export type LoginResult = { token: string; staff: Staff };

function read(name: string) {
  try { return sessionStorage.getItem(name) ?? ""; } catch { return ""; }
}

export function staffSession() { return read(SESSION); }
export function saveSession(token: string) {
  try {
    if (token) sessionStorage.setItem(SESSION, token);
    else sessionStorage.removeItem(SESSION);
  } catch {
    if (token) throw new Error("请开启浏览器会话存储后登录。");
  }
}

export function clearLegacyCredentials() {
  try {
    for (const key of ["csa.apiKey", "csa.refundApproverKey", "csa.modelConnection"]) sessionStorage.removeItem(key);
  } catch { /* No session storage available. */ }
}

export function loadCustomerKey() { return read(CUSTOMER_KEY); }
export function saveCustomerKey(value: string) {
  try { sessionStorage.setItem(CUSTOMER_KEY, value.trim()); } catch { /* unavailable */ }
}
