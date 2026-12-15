import { useEffect, useId, useRef, useState } from "react";
import type { FormEvent } from "react";
import { adminApi } from "../api/admin";
import type { StaffMember, StaffPermissions, StaffRole } from "../api/admin";
import { ApiError } from "../api/client";
import { BusinessImportForm } from "../components/BusinessImportForm";

type Directory =
  | { status: "loading" }
  | { status: "ready"; staff: StaffMember[] }
  | { status: "error"; message: string };

const roleLabels: Record<StaffRole, string> = { agent: "客服", supervisor: "主管" };
const accountSeparators = /[\r\n,，]/;

function isStaffMember(value: unknown): value is StaffMember {
  if (!value || typeof value !== "object") return false;
  const { id, accounts, enabled, role } = value as Partial<StaffMember>;
  return typeof id === "string" && typeof enabled === "boolean"
    && (role === "agent" || role === "supervisor")
    && Array.isArray(accounts) && accounts.every(account => typeof account === "string");
}

function formatAccounts(accounts: string[]) {
  return accounts.some(account => accountSeparators.test(account) || account.startsWith("["))
    ? JSON.stringify(accounts, null, 2)
    : accounts.join("\n");
}

function parseAccounts(text: string) {
  let items = text.split(accountSeparators);
  if (text.trimStart().startsWith("[")) {
    try {
      const list: unknown = JSON.parse(text);
      if (!Array.isArray(list) || !list.every(item => typeof item === "string")) return null;
      items = list;
    } catch {
      return null;
    }
  }
  return [...new Set(items.map(account => account.trim()).filter(Boolean))];
}

function permissionMessage(error: unknown) {
  if (!(error instanceof ApiError)) return undefined;
  if (error.status === 403) return "需要管理员权限。请使用管理员账号登录。";
  if (error.status === 401) return "登录已失效，请重新登录。";
}

export function AdminManagementView({ onProductsImported }: { onProductsImported: () => void }) {
  const [directory, setDirectory] = useState<Directory>({ status: "loading" });
  const [reload, setReload] = useState(0);
  const [busy, setBusy] = useState(false);
  const [staffError, setStaffError] = useState("");
  const [issuedPassword, setIssuedPassword] = useState<{ id: string; value: string } | null>(null);
  const issuedPasswordPanel = useRef<HTMLElement>(null);

  useEffect(() => {
    if (issuedPassword) issuedPasswordPanel.current?.focus();
  }, [issuedPassword]);

  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      try {
        const result = await adminApi.listStaff(controller.signal);
        if (!Array.isArray(result?.staff) || !result.staff.every(isStaffMember)) {
          throw new Error("服务未返回有效的员工列表。");
        }
        if (!controller.signal.aborted) setDirectory({ status: "ready", staff: result.staff });
      } catch (error) {
        if (controller.signal.aborted) return;
        setDirectory({
          status: "error",
          message: permissionMessage(error) ?? (error instanceof Error ? error.message : "员工列表加载失败")
        });
      }
    }
    void load();
    return () => controller.abort();
  }, [reload]);

  async function runRequest<T>(request: () => Promise<T>): Promise<T> {
    setBusy(true);
    setIssuedPassword(null);
    setStaffError("");
    try {
      return await request();
    } catch (error) {
      const message = permissionMessage(error);
      if (message) setDirectory({ status: "error", message });
      throw error;
    } finally {
      setBusy(false);
    }
  }

  async function saveStaff(request: () => Promise<{ staff: StaffMember; temporary_password?: string }>) {
    try {
      const { staff: updated, temporary_password: temporaryPassword } = await runRequest(request);
      if (!isStaffMember(updated)) throw new Error("服务未返回有效的员工记录。");
      setDirectory(current => {
        if (current.status !== "ready") return current;
        const staff = [...current.staff.filter(item => item.id !== updated.id), updated];
        staff.sort((left, right) => left.id.localeCompare(right.id));
        return { status: "ready", staff };
      });
      if (temporaryPassword) setIssuedPassword({ id: updated.id, value: temporaryPassword });
      return true;
    } catch (error) {
      setStaffError(error instanceof Error ? error.message : "员工操作失败");
      return false;
    }
  }

  if (directory.status !== "ready") {
    return (
      <div className="page is-narrow">
        <section className="panel panel-body">
          {directory.status === "loading" ? (
            <p className="empty" role="status">正在检查管理权限…</p>
          ) : (
            <div className="form-stack">
              <p className="connection-feedback is-error" role="alert">{directory.message}</p>
              <div className="form-actions">
                <button className="btn" type="button" onClick={() => {
                  setDirectory({ status: "loading" });
                  setReload(current => current + 1);
                }}>重试</button>
              </div>
            </div>
          )}
        </section>
      </div>
    );
  }

  function startStaffAction() {
    setIssuedPassword(null);
    setStaffError("");
  }

  return (
    <div className="page">
      {issuedPassword && (
        <section className="panel panel-body form-stack" aria-label="员工临时密码" ref={issuedPasswordPanel} tabIndex={-1}>
          <div className="form-stack">
            <div>
              <h2>员工临时密码</h2>
              <p className="form-hint">账号为 {issuedPassword.id}。请将临时密码安全交给员工，首次登录时需修改。关闭后无法再次查看。</p>
            </div>
            <code className="admin-issued-key">{issuedPassword.value}</code>
          </div>
          <div className="form-actions">
            <button className="btn" type="button" onClick={() => setIssuedPassword(null)}>隐藏密码</button>
          </div>
        </section>
      )}
      {staffError && <p className="connection-feedback is-error" role="alert">{staffError}</p>}

      <div className="split">
        <section className="panel" aria-labelledby="admin-staff-title">
          <div className="panel-head">
            <h2 id="admin-staff-title">员工列表</h2>
          </div>
          {directory.staff.length ? (
            <ul className="admin-staff-list" role="list">
              {directory.staff.map(staff => (
                <StaffRow key={staff.id} staff={staff} busy={busy} onStart={startStaffAction} onSave={saveStaff} />
              ))}
            </ul>
          ) : (
            <div className="panel-body"><p className="empty">暂无可管理的员工。</p></div>
          )}
        </section>

        <section className="panel" aria-labelledby="admin-create-title">
          <div className="panel-head">
            <h2 id="admin-create-title">新增员工</h2>
          </div>
          <StaffForm busy={busy} onSave={(id, permissions) => saveStaff(() => adminApi.createStaff(id, permissions))} />
        </section>
      </div>

      <BusinessImportForm busy={busy} onImport={async payload => {
        const result = await runRequest(() => adminApi.importBusiness(payload));
        if (result.products > 0) onProductsImported();
        return result;
      }} />
    </div>
  );
}

function StaffRow({ staff, busy, onStart, onSave }: {
  staff: StaffMember;
  busy: boolean;
  onStart: () => void;
  onSave: (request: () => Promise<{ staff: StaffMember; temporary_password?: string }>) => Promise<boolean>;
}) {
  const [action, setAction] = useState<"edit" | "rotate" | null>(null);

  function openAction(next: "edit" | "rotate") {
    onStart();
    setAction(next);
  }

  async function updatePermissions(id: string, permissions: StaffPermissions) {
    const saved = await onSave(() => adminApi.updateStaff(id, permissions));
    if (saved) setAction(null);
    return saved;
  }

  async function resetPassword() {
    if (await onSave(() => adminApi.resetPassword(staff.id))) setAction(null);
  }

  return (
    <li className="admin-staff-row">
      <div className="admin-staff-summary">
        <div>
          <h3>{staff.id}</h3>
          <p>{roleLabels[staff.role]} · {staff.enabled ? "已启用" : "已停用"}</p>
        </div>
        <p>客户账号范围：{staff.accounts.length ? staff.accounts.join("、") : "无"}</p>
        <div className="admin-row-actions">
          <button className="btn sm" type="button" disabled={busy} aria-expanded={action === "edit"}
            onClick={() => openAction("edit")}>编辑</button>
          <button className="btn sm" type="button" disabled={busy}
            onClick={() => void onSave(() => adminApi.updateStaff(staff.id, { enabled: !staff.enabled }))}>
            {staff.enabled ? "停用" : "启用"}
          </button>
          <button className="btn sm" type="button" disabled={busy} aria-expanded={action === "rotate"}
            onClick={() => openAction("rotate")}>重置密码</button>
        </div>
      </div>
      {action === "edit" && (
        <StaffForm staff={staff} busy={busy} onCancel={() => setAction(null)} onSave={updatePermissions} />
      )}
      {action === "rotate" && (
        <div className="panel-body form-stack">
          <p className="form-hint">重置后，员工 {staff.id} 的旧密码和现有登录会话立即失效。</p>
          <div className="form-actions">
            <button className="btn sm" type="button" disabled={busy} onClick={() => setAction(null)}>取消</button>
            <button className="btn primary sm" type="button" disabled={busy} onClick={() => void resetPassword()}>确认重置</button>
          </div>
        </div>
      )}
    </li>
  );
}

function StaffForm({ staff, busy, onCancel, onSave }: {
  staff?: StaffMember;
  busy: boolean;
  onCancel?: () => void;
  onSave: (id: string, permissions: StaffPermissions) => Promise<boolean>;
}) {
  const [id, setId] = useState(staff?.id ?? "");
  const [role, setRole] = useState<StaffRole>(staff?.role ?? "agent");
  const [accountText, setAccountText] = useState(() => formatAccounts(staff?.accounts ?? []));
  const accountHint = useId();
  const accounts = parseAccounts(accountText);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !id.trim() || !accounts?.length) return;
    if (await onSave(id.trim(), { role, accounts }) && !staff) {
      setId("");
      setRole("agent");
      setAccountText("");
    }
  }

  return (
    <form className="panel-body form-stack" onSubmit={submit}>
      {!staff && (
        <label className="field">
          <span>员工账号</span>
          <input required autoComplete="off" value={id} disabled={busy} onChange={event => setId(event.target.value)} />
        </label>
      )}
      <label className="field">
        <span>角色</span>
        <select value={role} disabled={busy} onChange={event => setRole(event.target.value as StaffRole)}>
          <option value="agent">{roleLabels.agent}</option>
          <option value="supervisor">{roleLabels.supervisor}</option>
        </select>
      </label>
      <label className="field">
        <span>客户账号范围</span>
        <textarea className="input admin-textarea" rows={2} aria-describedby={accountHint}
          aria-invalid={accounts === null || undefined}
          value={accountText} disabled={busy} onChange={event => setAccountText(event.target.value)} required />
      </label>
      <p className="form-hint" id={accountHint}>多个账号用逗号或换行分隔。账号含分隔符时，可填写 JSON 字符串数组。</p>
      {accounts === null && <p className="connection-feedback is-error" role="alert">请填写有效的 JSON 字符串数组。</p>}
      <div className="form-actions">
        {onCancel && <button className="btn" type="button" disabled={busy} onClick={onCancel}>取消</button>}
        <button className="btn primary" type="submit" disabled={busy || !id.trim() || !accounts?.length}>
          {staff ? "保存权限" : "创建员工"}
        </button>
      </div>
    </form>
  );
}
