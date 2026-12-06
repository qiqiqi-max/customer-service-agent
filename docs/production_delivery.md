# 正式部署与验收

部署包含 MySQL、独立迁移任务和应用三个服务。应用镜像包含前端构建产物和锁定的后端依赖，默认监听宿主机上的 `127.0.0.1:8090`。MySQL 保存在命名卷内，使用 Compose 网络访问。

## 配置

从 `.env.production.example` 复制出 `.env.production`。将数据库密码、个人客服密钥和客户访问密钥替换为独立的随机值，并在 `DATABASE_URL` 中使用应用数据库的账号及密码。若密码包含 URL 特殊字符，应对 URL 中的密码部分编码。

在 `STAFF_ACCESS_JSON` 中为初始管理员配置 `can_manage`，为退款主管配置 `can_approve_refunds`，为知识审核员配置 `can_review_faq`。给每个身份分配实际可访问的客户账号。正式环境需要 MySQL 和个人客服鉴权，模拟模式和模拟业务数据源会导致启动失败。

Compose 以同源方式提供前端及 API。需要从其他机器访问时，在服务所在主机配置 HTTPS 反向代理，将请求转发到应用的回环端口。已有本地服务占用 `8090` 时，先在独立环境文件中使用另一个 `APP_PORT`。

## 首次启动

```sh
docker compose --env-file .env.production config --quiet
docker compose --env-file .env.production up --build --wait --wait-timeout 180
docker compose --env-file .env.production ps
```

MySQL 健康后，`migrate` 服务执行 `alembic upgrade head`。迁移成功后启动应用。应用启动时核对数据库迁移版本，运行期间通过 `/ready` 检查数据库连通性。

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
