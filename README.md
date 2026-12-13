# Customer Service Agent

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Backend-009688?style=flat-square&logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React%20%2B%20Vite-Workbench-3b82f6?style=flat-square&logo=react&logoColor=white)
![MySQL](https://img.shields.io/badge/MySQL-Persistence-4479A1?style=flat-square&logo=mysql&logoColor=white)

面向电商的智能客服工作台，支持知识库问答、订单与物流查询、人工工单、退款审批、会话质检和 FAQ 审核。

默认分支 `main` 提供客户门户和员工工作台，支持员工权限管理、商品／订单／物流数据导入，以及工单认领、回复与结单。退款由人工审批后执行，客户可在原会话查看进度。项目使用 FastAPI、React 与 MySQL，提供 [Docker Compose 部署手册](docs/production_delivery.md)。

## 工单回复可靠性（V1.1）

启用客户工单后，服务启动时会自动运行后台执行器。客户消息和回复任务一起提交到 MySQL 或本地 SQLite，无需另启进程。每个进程最多同时处理 4 个任务，新消息会唤醒执行器，空闲时每秒检查一次。

单次生成限时 45 秒。超时、限流或上游临时故障会在 2 秒、5 秒后重试，最多尝试 3 次。无有效回复、配置错误或重试耗尽会转人工。任务租约为 90 秒，停机时最多等待 10 秒，未完成任务由后续进程在租约到期后接手。多次尝试可能产生多次模型调用，同一条客户消息最多保存一条机器人回复。

升级前请停止旧实例并备份数据库。正常启动会执行迁移。历史未回复且没有任务的开放工单会进入人工待办。详见[工单任务排查和回滚](docs/ticket-reply-operations.md)。

## 实时工单（V1.2）

客户页和客服待办通过带鉴权请求头的 SSE 接收变更提醒，首次打开显示最近 30 条消息，可加载更早记录。可见页面按消息 ID 补齐变更，断线期间每 2.5 秒检查更新，连接恢复后停止轮询。页面隐藏时关闭订阅，重新可见时重新同步。

反向代理需关闭事件流缓冲，读取超时应大于 35 秒。服务端每 15 秒发送心跳。迁移 0009 新增 ticket_events，记录随工单级联删除。从当前版本退回旧版会删除部分数据，请先查看[分版本回滚说明](docs/ticket-reply-operations.md)。

## Agent 评测、记忆与运营看板

- 在项目根目录运行 `uv run python -m backend.evaluations.run`。默认用隔离数据和模拟模型，覆盖 17 条检索与 6 个 Agent 场景。结果用于回归比较，不代表线上模型质量。
- FAQ 结合 BM25、领域概念余弦相似度和倒数排名融合（RRF），按产品型号过滤，不依赖外部向量服务。
- 回复使用最近 20 条消息及早期对话的有限词表摘要。客户可主动选择简短或详细风格，30 天后失效，可随时清除；失效不等同于立即物理删除。
- 客户可为已结工单评分。员工看板展示时延、成功率、待处理量和评分。费用只在各轮用量与价格均完整时估算，缺失不代表免费。接口与价格配置见 [API.md](docs/API.md)。

## 界面预览


以下两张截图展示当前工作台，使用模拟数据。

### 桌面端 · 客户接待

<img src="docs/images/workbench-desktop.png" alt="桌面接待工作台：左侧会话列表、中间客户消息、右侧工作面板" width="1000">

### 移动端 · 运营看板

<img src="docs/images/workbench-mobile.png" alt="移动运营看板：工单指标、客户评分和每日会话趋势" width="320">

## 项目能力

- 接待工作台：提供客服对话、商品范围选择和接待上下文展示。`/api/v3/bots/chat/completions` 支持 `stream: true` 流式输出，DeepSeek / 智谱 / 火山引擎都会边生成边推送。
- 知识问答：支持本地 FAQ/MySQL 知识数据，也预留 Dify Dataset 检索入口。
- 业务工具：封装订单查询、物流查询和退款申请等售后能力。
- 退款审批：退款申请先进入 `pending_approval`，经人工批准后才允许执行，避免 Agent 直接改动订单状态。
- 会话持久化：保存会话、消息、工具调用记录，便于追踪一次回复的来源。
- 质检复盘：按会话读取完整的多轮客户与客服消息，结合规则配置检查漏答、风险话术和工具使用情况，并保存质检结果。
- FAQ 沉淀：将问答脱敏后提交候选，在「质检复盘」审核发布后才进入检索。
- 多模型适配：兼容 DeepSeek、智谱、火山引擎和 OpenAI Compatible API。
- MySQL 数据层：商品、订单、物流、FAQ、会话和质检数据统一落库，方便用 Navicat 查看。

[本地复现指南](docs/README_LOCAL_REPRO.md) · [API 文档](docs/API.md)

## 自定义模型服务商

由管理员在服务端环境变量或 `.env.local` 配置允许的地址，多个地址用逗号分隔。保存后重启后端：

```dotenv
CUSTOM_LLM_BASE_URLS=https://llm.example.com/v1,https://gateway.example.com/openai/v1
```

打开 **接入配置 → 模型服务商 → 自定义服务商**，选择已允许的 Base URL，填入模型 ID 和该服务的 API Key，再点 **测试连接 → 保存并使用**。仅兼容 OpenAI 格式的 Chat Completions 接口，不支持只提供 Responses API 的服务。配置保留在当前标签页，不写入服务端数据库，也不改变客户工单后台模型。

只应允许组织信任的公网 HTTPS 域名：选中后，模型输入及工具上下文可能被发送给该服务商。工作台不能自行添加目的地，自定义请求不跟随重定向、不使用进程的代理环境变量。生产环境仍应限制出站网络访问。

## 技术栈

### 后端

- FastAPI：提供对话、商品、会话、工具轨迹等 HTTP API。
- SQLAlchemy：统一管理 MySQL/SQLite 数据访问。
- Alembic：管理数据库迁移。
- PyMySQL：连接本地或远程 MySQL。
- Python 3.10+：实现 Agent 编排、业务工具和质检规则。

### 前端

- React：构建客服工作台界面。
- Vite：负责本地开发服务和前端打包。
- TypeScript：给前端组件和数据结构提供类型约束。
- Lucide Icons：提供工作台图标。

### 模型与知识库

- DeepSeek / 智谱 / 火山引擎：作为可切换的大模型提供方。
- OpenAI Compatible：兼容同类 Chat Completions 接口。
- Dify Dataset：作为可选的外部知识库检索来源。
- MySQL FAQ：作为本地可控的 FAQ 数据来源。

## 架构说明

项目按照“前端工作台 + 后端 API + Agent 编排 + 业务工具 + 数据存储”的方式拆分。

```text
customer-service-agent/
|-- backend/
|   |-- main.py             # FastAPI API and local entry point
|   |-- production_app.py   # Container entry point
|   |-- app/                # Agent, API, services and repositories
|   |-- data/               # Business data access modules
|   |-- evaluations/        # Offline regression fixtures
|   |-- tools/              # Agent tools and data maintenance commands
|   \`-- alembic/            # Database migration revisions
|-- frontend/               # React + Vite
|-- scripts/                # Windows entry points
|-- docs/
|-- tests/
|-- alembic.ini
\`-- compose.yaml
```

## 核心流程

### 客户对话与人工工单

客户从 `/customer` 进入，客服在 `/workbench` 的「客服待办」认领和处理工单。客户可以新建对话并选填订单号，服务端会验证订单归属。AI 先接待，客户也可以随时转人工。员工认领后，由该员工回复和结单。消息、工单状态、负责人以及结单时间会保存在数据库中，客户可以重新打开历史对话查看结果。

在 `.env.local` 中配置两个入口的访问密钥。同一个客户账号必须包含在至少一位客服的授权范围中，每位客服使用不同的 ID。下面的值是占位符，使用时替换为两个独立的随机密钥。

```env
STAFF_ACCESS_JSON=[{"id":"agent-1","api_key":"replace-with-random-staff-key","accounts":["100000"]}]
CUSTOMER_ACCESS_JSON=[{"account_id":"100000","api_key":"replace-with-random-customer-key"}]
```

启动工作台时运行 `alembic upgrade head`，当前工单迁移版本为 `0012_unify_support_workflows`。客服在「接入配置」填写个人密钥。正式环境使用服务端模型配置和实际业务数据，工单状态和消息保存在同一个数据库。

### 员工与业务管理

给 `STAFF_ACCESS_JSON` 中指定的管理员账号加上 `"can_manage":true`，并应用迁移 `0008_managed_staff`。管理员填入个人密钥后可以在「员工与业务管理」创建员工、修改客户权限、停用或启用账号、轮换密钥。普通客服处理授权客户的工单，主管还可以审批退款和审核 FAQ。停用或收回权限后，受影响的工单自动回到人工待办。服务只保存员工密钥的摘要，完整密钥在创建或轮换时显示。通过环境配置的账号在服务端配置文件中维护。

业务数据源为 `mysql` 时，管理员可在同一页面导入商品、订单和物流事件。支持粘贴或上传 JSON，页面内有示例。导入事务会校验订单归属及物流数据的一致性，重复导入相同记录会更新对应数据。 [导入 API 和示例](docs/API.md#staff-administration-and-business-import)

### 售后待办与退款进度

部署该版本前应用迁移 `0009_after_sales_workflow`。负责工单的客服可以对已关联的订单发起退款申请。退款主管在「售后待办」批准、拒绝、执行退款或记录失败复核，知识审核员也可从待办打开指定 FAQ。客户可在原会话中查看退款进度，包括已结单会话。

工单退款支持本地业务数据源。执行会更新本地订单及退款记录，实际资金到账以支付渠道为准。执行失败的记录保留原状态，主管填写复核说明后可在处理历史查阅。

1. 客户在工作台发起问题。
2. 后端接收消息，整理会话上下文、商品范围和账户信息。
3. Agent 根据问题检索知识库，必要时调用订单、物流、退款工具。
4. 大模型结合系统提示、知识库内容和工具结果生成客服回复。
5. 后端保存会话、消息、工具结果、质检结果和 FAQ 候选数据。
6. 质检或总结前校验会话是否形成有效问答，避免对空会话或单边消息生成虚假结论。
7. 前端展示回复内容、客户信息、工具轨迹和可复盘记录。

### 退款流程

退款采用独立申请状态机，不把“申请成功”误认为“退款完成”：

```text
客户确认订单
    -> Agent 创建退款申请（pending_approval）
    -> 人工批准（approved）
    -> 执行退款（executed）
    -> 订单状态更新为“已退款”
```

如果人工拒绝，申请进入 `rejected`，订单保持原状态；如果执行前未完成人工批准，接口会拒绝执行。执行过程出现业务错误时，应保留失败原因并进入人工处理流程。

批准、拒绝和执行退款需要审批人密钥（`REFUND_APPROVER_KEYS`），普通业务密钥（`API_KEYS`）调用这三个接口会返回 403。配置了 `API_KEYS` 但没有配置审批人密钥时，退款操作对所有调用方关闭；两者都为空时视为本地开发，接口不做鉴权，启动时会输出告警日志。详见 [API.md](docs/API.md#refund-approval-flow)。

后端开启鉴权后，在工作台「配置」页填写 API 密钥；审批人另外填写审批人密钥。两个密钥都只保存在当前标签页的 `sessionStorage` 中，关闭标签页即清除。

多人使用的环境配置 `STAFF_ACCESS_JSON`，为每位客服绑定独立密钥、可访问的客户账号和审核权限。启用后，退款记录会写入实际客服 ID。详见 [客服身份和授权](docs/API.md#staff-access)。

## MySQL 与 Dify 分工

- MySQL：保存结构化业务数据，包括商品、订单、物流、会话、消息、工具调用、质检记录和 FAQ 候选。
- Dify：保存可检索的知识库文档，适合放商品说明、售后政策、活动规则和客服问答资料。
- 当前项目默认可以使用 MySQL 本地数据运行；切到 Dify 时，需要在 `.env.local` 中配置 `KNOWLEDGE_PROVIDER=dify`、`DIFY_API_KEY` 和 Dataset ID。

## 数据库设计

当前 MySQL 侧包含这些核心表：

- `products`：商品名称、描述和图片地址。
- `orders`：订单状态、客户账号、商品和物流单号。
- `refund_requests`：退款申请、审批状态、执行时间、失败原因，以及审批人、拒绝人、执行人（`approved_by` / `rejected_by` / `executed_by`，记录密钥指纹，不存密钥原文）。
- `tracking_events`：物流轨迹节点。
- `faq_documents`：已沉淀的 FAQ 知识。
- `conversations`：会话主表。
- `messages`：会话消息，外键关联 `conversations`。
- `tool_calls`：工具调用记录，外键关联 `conversations`。
- `quality_reviews`：质检记录，可关联会话。
- `faq_candidates`：客服接待中沉淀出的 FAQ 候选，可关联会话。

Alembic 负责维护表结构迁移。当前迁移已经覆盖会话表外键、退款申请表和退款操作人字段。正式模式只维护表结构，启动和订单查询都不会自动写入演示数据。

## 本地启动

### 1. 安装后端依赖

```powershell
python -m pip install uv  # 已安装 uv 时跳过
.\scripts\setup_backend.ps1
```

两个 Windows 启动脚本都会自动执行上述依赖检查。IDE 请选择 `.venv\Scripts\python.exe`。若提示 `No module named 'arkitect'`，可用 `uv run --frozen python -c "import backend.main"` 验证项目环境，避免在系统 Python 中单独安装或降级依赖。

### 2. 安装前端依赖

```powershell
cd frontend
npm install
cd ..
```

### 3. 准备 MySQL

本地创建项目数据库和项目专属用户。密码请按自己的环境调整：

```sql
CREATE DATABASE customer_service CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'customer_service_agent'@'127.0.0.1' IDENTIFIED BY 'change_me';
GRANT ALL PRIVILEGES ON customer_service.* TO 'customer_service_agent'@'127.0.0.1';
FLUSH PRIVILEGES;
```

这个用户只需要访问 `customer_service` 这个库。日常运行项目时建议使用项目专属账号，`root` 保留给数据库管理。

### 4. 配置环境变量

复制模板：

```powershell
Copy-Item .env.local.example .env.local
```

本地 MySQL 推荐配置：

```env
MOCK_MODE=False
LANGUAGE=zh
DATABASE_URL=mysql+pymysql://customer_service_agent:change_me@127.0.0.1:3306/customer_service
KNOWLEDGE_PROVIDER=mysql
BUSINESS_DATA_PROVIDER=mysql
```

如果要接真实大模型，需要把 `.env.local` 中对应厂商的 API Key 和模型名改成有效值。仓库里的示例值只是占位符。

### 5. 启动工作台

```powershell
.\scripts\start_workbench.ps1
```

启动脚本会加载 `.env.local` 并执行数据库迁移。在 CodeG 终端中只启动后端可用 `.\scripts\start_workbench.ps1 -BackendOnly`，同时启动前后端且不打开浏览器可用 `.\scripts\start_workbench.ps1 -NoBrowser`。后端默认监听本机 8090 端口，修改 `_FAAS_RUNTIME_PORT` 后需重启 Vite 以更新代理。

正式模式的空数据库需要导入实际商品和业务数据，新账号查询订单会返回空列表。

只有 `MOCK_MODE=True` 或 `BUSINESS_DATA_PROVIDER=mock` 才自动生成演示数据，请使用专门的演示数据库。也可以在演示数据库中显式初始化样例数据：

```powershell
.\.venv\Scripts\python.exe -m backend.tools.seed_mysql_data
```

需要重置基础数据时，可以手动执行：

```powershell
.\.venv\Scripts\python.exe -m backend.tools.seed_mysql_data --reset
```

前端工作台：

```text
http://127.0.0.1:5175
```

后端健康检查：

```text
http://127.0.0.1:8090/ready
```

## API 文档

常用接口：

- `GET /ready`：服务就绪检查。
- `GET /api/products`：商品列表。
- `POST /api/chat`：工作台对话。
- `GET /api/conversations`：会话列表。
- `GET /api/conversations/{conversation_id}`：会话详情。
- `GET /api/conversations/{conversation_id}/tool-calls`：工具调用轨迹。
- `GET /api/refunds/{refund_id}`：退款申请详情。
- `POST /api/refunds/{refund_id}/approve`：人工批准退款申请。
- `POST /api/refunds/{refund_id}/reject`：人工拒绝退款申请。
- `POST /api/refunds/{refund_id}/execute`：执行已批准的退款。

更多接口说明见 [API.md](docs/API.md)。

## 知识库文件

项目提供两份可导入 Dify 的知识库文档：

- [docs/dify_product_service_knowledge.md](docs/dify_product_service_knowledge.md)
- [docs/dify_faq_knowledge.md](docs/dify_faq_knowledge.md)

Dify FAQ 通过文档元数据隔离账号：私有文档设置字符串字段 `account_id`，公共资料设置 `visibility=public` 并移除 `account_id` 字段。工作台审核通过的 FAQ 存在 MySQL，启用 Dify 时同样会按客户账号参与检索。旧文档只有正文或文件名中的账号信息时不会被当作归属证明，需要先补齐元数据。若商品和 FAQ 共用一个 Dataset，所有文档都遵守这一规则；独立商品 Dataset 可继续存放未标记的公共商品资料。详见 [API.md](docs/API.md#dify-document-ownership)。

## 测试

- 后端和中文 FAQ 检索回归运行 `uv run pytest -q`。
- 浏览器测试在 `frontend/` 下运行 `npm ci`、`npx playwright install --only-shell chromium` 和 `npm run test:e2e`。
- MySQL 集成测试将 `TEST_MYSQL_URL` 指向空的专用 MySQL 8.0 数据库 `csa_test`，再运行 `uv run pytest -q tests/test_mysql_integration.py`。测试会在该库执行迁移、并发退款和回滚。
- 客户与客服的浏览器联调使用独立的 MySQL 测试库。构建前端后，将 `TEST_TICKET_MYSQL_URL` 指向专用 `csa_ticket_test` 库，将 `TICKET_E2E_BASE_URL` 设为 `http://127.0.0.1:4187`（端口被占用或保留时可换用其他空闲端口），在 `frontend/` 运行 `npm run test:e2e -- e2e/support-tickets.spec.ts`。测试会启动后端，写入测试工单，并验证客服接管、回复、结单和刷新后恢复。

## 验证状态

当前已验证：

- 前端 `npm run build` 可以完成生产构建。
- 后端测试覆盖路由鉴权、会话持久化、知识库调用、流式输出、迁移链路和质检基础逻辑，用 `uv run pytest` 运行。测试使用临时 SQLite 文件，不会写入开发数据库。
- GitHub Actions（`.github/workflows/ci.yml`）在每次推送和 PR 时运行后端测试与前端构建。
- 多轮会话质检会拒绝未形成完整客户提问和客服回复的会话。
- 后端健康检查接口可用，`/ready` 会对数据库执行一次真实查询。
- 商品列表和会话列表接口可用。
- MySQL 迁移已到 `0012_unify_support_workflows`，空库可以从头执行 `alembic upgrade head`。
- MySQL 启动数据脚本支持非破坏式补齐和手动重置。

需要注意：真实 AI 对话依赖有效的模型 API Key、模型名和知识库配置。使用占位环境变量时，`/api/chat` 可能返回模型配置错误，这是预期的配置问题，不是前端或数据库启动问题。

## 部署说明

项目以本地 MySQL + 本地前后端启动为部署方式，按上面「本地启动」的步骤运行即可。

正式环境使用 Docker Compose 构建并启动 MySQL、迁移任务与应用。首次部署、升级、HTTPS 入口和验收见 [正式部署说明](docs/production_delivery.md)。数据保护和故障恢复见 [MySQL 备份恢复手册](docs/mysql_backup.md)。
