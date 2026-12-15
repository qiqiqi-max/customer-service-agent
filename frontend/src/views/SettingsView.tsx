import { Activity, Search, Settings, ShieldCheck } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { ModelSettings } from "../components/ModelSettings";

export function SettingsView(props: { onModelChange: (message: string) => void }) {
  return (
    <div className="page is-narrow">
      <ModelSettings onChange={props.onModelChange} />
      <section className="panel">
        <div className="panel-head">
          <div>
            <h2>其他服务配置</h2>
            <p>以下服务由服务器环境配置管理</p>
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
            title="员工登录"
            value="账号与密码"
            note="在「员工与业务管理」分配客户范围和审核权限。"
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
