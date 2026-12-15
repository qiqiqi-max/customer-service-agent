import { Eye, EyeOff, Headphones, KeyRound, Loader2, UserRound } from "lucide-react";
import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { App } from "../App";
import { api } from "../api/client";
import { clearLegacyCredentials, saveSession, staffSession } from "../api/credentials";
import type { Staff } from "../api/credentials";

export function StaffLogin() {
  const [staff, setStaff] = useState<Staff | null>(null);
  const [checking, setChecking] = useState(() => !!staffSession());
  const [changing, setChanging] = useState(false);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [visible, setVisible] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");

  function resetForm() {
    setPassword(""); setNext(""); setConfirm(""); setVisible(false); setMessage("");
  }

  function signedOut() {
    saveSession("");
    setStaff(null);
    setChanging(false);
    resetForm();
  }

  useEffect(() => {
    let cancelled = false;
    clearLegacyCredentials();
    function expired() {
      signedOut();
      setMessage("登录已过期，请重新登录。");
    }
    window.addEventListener("csa:expired", expired);
    if (staffSession()) {
      api.me().then(result => {
        if (!cancelled) setStaff(result);
      }).catch(() => {
        if (!cancelled) expired();
      }).finally(() => { if (!cancelled) setChecking(false); });
    } else setChecking(false);
    return () => { cancelled = true; window.removeEventListener("csa:expired", expired); };
  }, []);

  async function logout() {
    const pending = api.logout();
    signedOut();
    try { await pending; } catch { setMessage("本机已退出，服务器未确认注销。"); }
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    if (staff && next !== confirm) { setMessage("两次输入的新密码不一致。"); return; }
    setBusy(true);
    setMessage("");
    try {
      const result = staff ? await api.changePassword(password, next) : await api.login(username.trim(), password);
      saveSession(result.token);
      setStaff(result.staff);
      setChanging(false);
      resetForm();
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "操作失败，请稍后重试。");
    } finally { setBusy(false); }
  }

  if (checking) return <main className="login-page" role="status">正在验证登录状态…</main>;
  if (staff && !staff.must_change && !changing) {
    return <App staff={staff} onLogout={() => void logout()} onPassword={() => setChanging(true)} />;
  }

  return (
    <main className="login-page">
      <section className="login-card" aria-labelledby="login-heading">
        <div className="login-mark"><Headphones size={32} strokeWidth={1.8} /></div>
        <h1 id="login-heading">{staff ? staff.must_change ? "设置新密码" : "修改密码" : "客服中控台"}</h1>
        <p className="login-intro">{staff ? staff.id + (staff.must_change ? " · 首次登录请修改临时密码" : " · 修改后其他设备将退出登录") : "使用员工账号登录工作台"}</p>
        <form className="form-stack" onSubmit={submit}>
          {!staff && <label className="field">
            <span>员工账号</span>
            <div className="login-control">
              <UserRound size={18} />
              <input autoComplete="username" placeholder="请输入员工账号" required maxLength={100}
                value={username} onChange={event => setUsername(event.target.value)} />
            </div>
          </label>}
          <div className="field">
            <label htmlFor="login-password">{staff ? staff.must_change ? "临时密码" : "当前密码" : "密码"}</label>
            <div className="login-control">
              <KeyRound size={18} />
              <input id="login-password" type={visible ? "text" : "password"} required autoComplete="current-password"
                maxLength={256} value={password} onChange={event => setPassword(event.target.value)}
                placeholder={staff?.must_change ? "再次输入临时密码" : "请输入密码"} />
              <button className="icon-btn" type="button" aria-label={visible ? "隐藏密码" : "显示密码"} aria-pressed={visible} onClick={() => setVisible(!visible)}>
                {visible ? <EyeOff size={18} /> : <Eye size={18} />}
              </button>
            </div>
          </div>
          {staff && <>
            <label className="field"><span>新密码</span>
              <input type="password" required minLength={12} maxLength={256} autoComplete="new-password"
                value={next} placeholder="至少 12 位" onChange={event => setNext(event.target.value)} />
            </label>
            <label className="field"><span>确认新密码</span>
              <input type="password" required minLength={12} maxLength={256} autoComplete="new-password"
                value={confirm} placeholder="再输入一次新密码" onChange={event => setConfirm(event.target.value)} />
            </label>
          </>}
          {message && <p className="connection-feedback is-error" role="alert">{message}</p>}
          <button className="btn primary login-submit" disabled={busy} type="submit">
            {busy && <Loader2 className="spin" size={17} />}{staff ? "保存新密码" : "登录"}
          </button>
          {staff && <button className="btn ghost" type="button" disabled={busy}
            onClick={() => { if (staff.must_change) void logout(); else { resetForm(); setChanging(false); } }}>
            {staff.must_change ? "退出登录" : "取消"}
          </button>}
        </form>
        {!staff && <p className="login-note">首次登录或忘记密码，请联系管理员。</p>}
      </section>
    </main>
  );
}
