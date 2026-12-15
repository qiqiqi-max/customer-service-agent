# 正式部署与验收

部署包含 MySQL、独立迁移任务和应用三个服务。应用镜像包含前端构建产物和锁定的后端依赖，默认监听宿主机上的 `127.0.0.1:8090`。MySQL 保存在命名卷内，使用 Compose 网络访问。

## 配置

从 `.env.production.example` 复制出 `.env.production`。将数据库密码、个人客服密钥和客户访问密钥替换为独立的随机值，并在 `DATABASE_URL` 中使用应用数据库的账号及密码。若密码包含 URL 特殊字符，应对 URL 中的密码部分编码。

在 `STAFF_ACCESS_JSON` 中为初始管理员配置 `can_manage`，为退款主管配置 `can_approve_refunds`，为知识审核员配置 `can_review_faq`。给每个身份分配实际可访问的客户账号。正式环境需要 MySQL 和个人客服鉴权，模拟模式和模拟业务数据源会导致启动失败。

Compose 以同源方式提供前端及 API。需要从其他机器访问时，在服务所在主机配置 HTTPS 反向代理，将请求转发到应用的回环端口。已有本地服务占用 `8090` 时，先在独立环境文件中使用另一个 `APP_PORT`。

使用管理员统一配置时，请在部署前生成独立的 Fernet 密钥，写入 `.env.production` 的 `MODEL_ENCRYPTION_KEY`。所有应用实例使用相同值，单独加密备份。可在已安装项目依赖的环境运行 `uv run --frozen python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`。自定义服务商需加入 `CUSTOM_LLM_BASE_URLS`。未保存界面配置时继续使用环境默认模型。

### 流式响应与停机

在 `POST /api/chat` 的 JSON 请求体中设置 `"stream": true` 可接收 NDJSON 流。应用默认以单进程运行。升级前先停止接收新流量。收到停止信号后，Uvicorn 最多等待 45 秒，随后取消尚未结束的请求，长连接可能中断。工单回复 worker 另有 10 秒收尾时间。Compose 在 60 秒后强制停止仍未退出的容器。

### 日志与告警

Compose 的 `app` 设置了 `LOG_TO_STDOUT=true`，应用日志仅写入标准输出。原先采集容器内 `app.log` 的部署需要切换到容器日志。Docker 使用 `json-file` 轮转，每个文件上限 `20m`，最多保留 5 个。按[工单回复告警规则](ticket-reply-operations.md)检查最近一小时的记录：

```bash
set -o pipefail
docker compose --env-file .env.production logs --no-log-prefix --no-color --since 1h app | uv run python -m backend.tools.reply_handoff_alert
```

先确认日志读取成功。容器重建或日志轮转可能导致记录不足一小时，此时低于阈值不能证明服务健康。脚本只输出判断结果，不发送通知。

### Nginx 反向代理

仓库提供单端口 TLS 终结模板 [deploy/nginx/customer-service-agent.conf](../deploy/nginx/customer-service-agent.conf)（`listen 443 ssl`）。部署前请将 `server_name` 改为实际域名，按 `APP_PORT` 修改 upstream 端口，并将占位的 `ssl_certificate` / `ssl_certificate_key` 替换为运营方托管的证书与私钥路径（不要把证书私钥放进仓库或镜像），启用后执行 `nginx -t` 校验并重载。模板已关闭 `proxy_buffering`、`proxy_cache` 与 `gzip` 以避免缓冲流式 NDJSON/SSE 帧，保留 HTTP/1.1、`$remote_addr` 的 `X-Forwarded-For` 与 `$scheme`，放宽读写超时，并把请求体限制设为 `20m`。

## 首次启动

```sh
docker compose --env-file .env.production config --quiet
docker compose --env-file .env.production up --build --wait --wait-timeout 180
docker compose --env-file .env.production ps
```

MySQL 健康后，`migrate` 服务执行 `alembic upgrade head`。迁移成功后启动应用。应用启动时核对数据库迁移版本，运行期间通过 `/ready` 检查数据库连通性。

迁移完成后，用以下命令为环境中定义的管理员设置密码。将 `admin-1` 换成真实 ID，按提示输入至少 12 位密码。恢复该账号密码时也可执行此命令。不要将密码放在命令行参数中。

```sh
docker compose --env-file .env.production exec app python -m backend.tools.staff_password admin-1
```

为其他环境账号分别执行同一命令，已设密码的员工不再接受旧密钥登录。新建或迁移数据库中的员工时，在「员工与业务管理」创建员工或重置密码，安全交付一次性显示的临时密码。首次登录须完成改密。升级前先迁移使用旧密钥的客户端，再启用对应账号密码。管理员在「接入配置」保存模型后，后续工作台请求及后台工单都将使用该配置。

确认 `/ready` 返回 `ready`，并分别使用本地管理员、客服、主管和客户配置验收。管理员可登录工作台及打开「员工与业务管理」。客服和客户可查看分配范围内的工单。主管可打开「售后待办」处理退款和知识审核。浏览器与 MySQL 的回归流程见 GitHub Actions 的 `mysql` 任务。

## 升级与恢复

升级前创建备份，并在独立空库完成恢复验证。暂停写入业务后，构建目标版本，运行迁移任务，再启动应用。

```sh
docker compose --env-file .env.production build
docker compose --env-file .env.production stop app
docker compose --env-file .env.production run --rm migrate
docker compose --env-file .env.production up -d --wait app
```

若迁移失败，保留维护窗口并检查 `migrate` 日志。恢复时将备份还原到独立空库，确认数据及迁移版本，再用与该版本兼容的镜像启动。 [备份与恢复操作手册](mysql_backup.md)

换用自定义环境文件时，使用 `--env-file` 指定 Compose 插值文件，并让 `PRODUCTION_ENV_FILE` 指向同一文件，以便应用加载相同配置。

## 版本与恢复演练

`APP_REVISION` 写入镜像 OCI revision 标签。显式指定 `APP_IMAGE` 时，Compose 中应用和迁移服务引用同一镜像。发布单记录源码 SHA、镜像 ID（使用镜像仓库时记录内容摘要）、迁移版本、备份校验及恢复演练结果。标签只用于识别，不等同于不可变摘要；基础镜像尚未全部锁定 digest，因此不承诺重复构建得到逐字节相同的镜像。只推广已验收的同一制品，不从相同 SHA 重新构建来替代它。

CI 在一次性环境构建一次，确认迁移和应用使用相同镜像。备份恢复到不同空库后，以该镜像启动恢复应用并核对 `/ready` 及客户工单入口，同时检查原实例仍就绪。还用单独未迁移库启动候选，确认拒绝启动且原实例仍就绪；不运行破坏性生产演练。CI 不部署生产，这也不等于演练了跨版本降级。

对于旧版本恢复，先记录目标版本的镜像摘要与迁移版本，在隔离库确认两者匹配。若新迁移不向后兼容，不可让旧镜像直接连接升级后的库；应在维护窗口由负责人选择经验证的预迁移备份，评估切换后新增数据的可接受损失。由业务约定 RPO（允许丢失的数据时长）与 RTO（允许的恢复时长），定期用受限、加密、异地保存的备份演练，并记录耗时。未经验收不得覆盖生产库。

## 回环预检与备份恢复切换门槛

在隔离测试实例中使用非默认回环端口及明确命名的 `csa_release_*` 库。用专用非 root 账号，通过受控环境变量注入 `CSA_RELEASE_DATABASE_URL`（不要将连接串放在命令行或日志里），从候选版本的代码目录执行：

```sh
uv run python -m backend.tools.release_preflight --schema csa_release_candidate
```

该工具将会话设置为只读，并比对候选版本自带的 Alembic head 与实际库版本；不应用迁移、不探测外网。退出 0 表示版本匹配，1 表示不匹配；参数、连接或读库失败退出 2。它不检查权限配置、应用可用性或恢复数据的完整性。

回退演练顺序：保留原实例及其服务入口；备份一次性源库，恢复到另一空库；用拟启动版本运行上述预检；核对关键工单及退款数据、权限，并从独立端口确认 /ready 和客户入口。恢复实例失败时不要切流量，不要让旧应用访问和它不兼容的已升级库。涉及真实数据切换时须按实际发布政策处理写入窗口与数据损失边界，不能将本地通过当作生产审批。
