import { Activity, ChevronDown, KeyRound, Search, Settings, ShieldCheck } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { FormEvent, useState } from "react";
import { clearCredentials, loadCredentials, saveCredentials } from "../api/credentials";
import { ModelSettings } from "../components/ModelSettings";

export function SettingsView(props: { onCredentialsChange: (message: string) => void; onModelChange: (message: string) => void }) {
  const [apiKey, setApiKey] = useState(() => loadCredentials().apiKey);
  const [approverKey, setApproverKey] = useState(() => loadCredentials().approverKey);
  const [accessVersion, setAccessVersion] = useState(0);

  function handleSave(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    saveCredentials({ apiKey, approverKey });
    setAccessVersion((version) => version + 1);
    props.onCredentialsChange("访问密钥已保存，仅在当前标签页有效");
  }

  function handleClear() {
    clearCredentials();
    setApiKey("");
    setApproverKey("");
    setAccessVersion((version) => version + 1);
    props.onCredentialsChange("访问密钥已清除");
  }

  return (
    <div className="page is-narrow">
      <ModelSettings onChange={props.onModelChange} accessVersion={accessVersion} />
      <details className="panel access-settings">
        <summary className="panel-head">
          <div>
            <h2><KeyRound size={17} />高级设置：后台访问权限</h2>
            <p>仅在管理员启用后台访问校验时填写</p>
          </div>
          <ChevronDown className="access-chevron" size={18} />
        </summary>
        <form className="panel-body form-stack" onSubmit={handleSave}>
          <label className="field">
            <span>后台访问密钥</span>
            <input
              autoComplete="off"
              onChange={(event) => setApiKey(event.target.value)}
              placeholder="填写管理员提供的后台访问密钥"
              type="password"
              value={apiKey}
            />
          </label>
          <label className="field">
            <span>退款审批人密钥</span>
            <input
              autoComplete="off"
              onChange={(event) => setApproverKey(event.target.value)}
              placeholder="只有审批人需要填写，用于批准、拒绝和执行退款"
              type="password"
              value={approverKey}
            />
          </label>
          <p className="form-hint">
            这里填写管理员提供的访问凭据。仅在当前标签页有效，与上方的大模型 API Key 独立。
          </p>
          <div className="form-actions">
            <button className="btn" onClick={handleClear} type="button">清除</button>
            <button className="btn primary" type="submit">保存</button>
          </div>
        </form>
      </details>

      <section className="panel">
        <div className="panel-head">
          <div>
            <h2>其他服务配置</h2>
            <p>这些配置在后端 .env.local 中修改</p>
          </div>
          <Settings size={18} />
        </div>
        <div className="config-list">
          <ConfigRow
            icon={Search}
            title="知识库"
            value="Dify / MySQL"
            note="已审核 FAQ 存在 MySQL，可与 Dify 知识一起检索。"
          />
          <ConfigRow
            icon={Activity}
            title="业务系统"
            value="MySQL / 本地模拟 / HTTP 适配器"
            note="订单、物流、退款走 BUSINESS_DATA_PROVIDER。"
          />
          <ConfigRow
            icon={ShieldCheck}
            title="API 鉴权"
            value="X-API-Key"
            note="个人客服密钥的客户范围和审核权限由后台配置。"
          />
        </div>
      </section>
    </div>
  );
}

function ConfigRow(props: {
  icon: LucideIcon;
  note: string;
  title: string;
  value: string;
}) {
  const Icon = props.icon;
  return (
    <article className="config-row">
      <Icon size={20} />
      <div>
        <strong>{props.title}</strong>
        <span>{props.value}</span>
        <p>{props.note}</p>
      </div>
    </article>
  );
}
