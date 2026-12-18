# Customer Service Agent · 电商智能客服工作台

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Backend-009688?style=flat-square&logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React%20%2B%20Vite-Workbench-3b82f6?style=flat-square&logo=react&logoColor=white)
![MySQL](https://img.shields.io/badge/MySQL-Persistence-4479A1?style=flat-square&logo=mysql&logoColor=white)

客户在同一段对话里咨询商品、查订单和物流，也可以随时转人工。客服接手后能看到 AI 查过哪些资料、调用过哪些工具，并在原工单里跟进售后。退款须经人工审批后才能执行。

[界面预览](#界面预览) · [本地启动](#本地启动) · [离线评测](#离线评测) · [API 文档](docs/API.md) · [部署指南](docs/production_delivery.md)

## 从一条错误回复到回归测试

假设店铺规定质量问题退货由商家承担运费，AI 却告诉客户「运费由顾客承担」。

1. **核对依据**：客服在[执行轨迹](#ai-执行轨迹)中查看检索命中和工具状态，在[回复复核](#ai-回复复核)中对照原答和检索到的资料。
2. **人工纠正**：客服记录修正建议，负责人编辑后手动发送给客户。内部建议不会自动发出。
3. **生成样本**：标记已处理后，有 FAQ 审核权限的员工核对脱敏内容，设置必含「商家承担」、禁用「顾客承担」，下载 JSON。
4. **离线回放**：用同一组样本检查修改前后的答案，定位缺少必含短语或出现禁用短语的回复。离线回放不调用模型，也不会训练模型。

## 界面预览

以下截图来自当前工作台，使用模拟数据。点击图片可查看原图。

### 客服待办与智能客服助手

左侧按优先级查看工单，中间核对客户对话，右侧查看交接摘要、处理建议和回复草稿。

[![客服待办：工单列表、客户对话和智能客服助手](docs/images/ticket-assistant.png)](docs/images/ticket-assistant.png)

### 从 AI 回复复核到评测样本

| 核对原答、检索依据和修正建议 | 确认脱敏问题，填写必含与禁用片段 |
| :--- | :--- |
| [![AI 回复复核：核对退货运费规则并标记已处理](docs/images/reply-review.png)](docs/images/reply-review.png) | [![生成评测样本：填写运费承担方并确认下载](docs/images/evaluation-sample.png)](docs/images/evaluation-sample.png) |

### 桌面端 · 客户接待

[![客户接待：最近会话、多轮对话与工作面板](docs/images/customer-reception.png)](docs/images/customer-reception.png)

### 移动端 · 运营看板

<a href="docs/images/operations-mobile.png"><img src="docs/images/operations-mobile.png" alt="移动端运营看板：近七天的会话趋势、工单结单率和客户评分" width="320"></a>

## 项目能力

- 接待工作台：提供客服对话、商品范围选择和接待上下文展示。`/api/v3/bots/chat/completions` 支持 `stream: true` 流式输出，DeepSeek / 智谱 / 火山引擎都会边生成边推送。
- 知识问答：本地 FAQ 支持 BM25 + BGE 向量双路召回与倒数排名融合（RRF），支持多轮商品追问，也可接入 Dify Dataset。
- 业务工具：封装订单查询、物流查询和退款申请等售后能力。
- 人工协作：支持实时工单、认领与转交、内部备注和 AI 辅助草稿，客服确认后发送。
- 退款审批：退款申请先进入 `pending_approval`，经人工批准后才允许执行，避免 Agent 直接改动订单状态。
- 会话持久化：保存会话、消息、工具调用记录，便于追踪一次回复的来源。
- 质检复盘：按会话读取完整的多轮客户与客服消息，结合规则配置检查漏答、风险话术和工具使用情况，并保存质检结果。
- FAQ 沉淀：将问答脱敏后提交候选，在「质检复盘」审核发布后才进入检索。
- 多模型适配：兼容 DeepSeek、智谱、火山引擎和 OpenAI Compatible API。
- MySQL 数据层：商品、订单、物流、FAQ、会话和质检数据统一落库，方便用 Navicat 查看。

[本地复现指南](docs/README_LOCAL_REPRO.md) · [API 文档](docs/API.md)

## 工单回复可靠性（V1.1）

启用客户工单后，服务启动时会自动运行后台执行器。客户消息和回复任务一起提交到 MySQL 或本地 SQLite，无需另启进程。每个进程最多同时处理 4 个任务，新消息会唤醒执行器，空闲时每秒检查一次。

单次生成限时 45 秒。超时、限流或上游临时故障会在 2 秒、5 秒后重试，最多尝试 3 次。无有效回复、配置错误或重试耗尽会转人工。任务租约为 90 秒，停机时最多等待 10 秒，未完成任务由后续进程在租约到期后接手。多次尝试可能产生多次模型调用，同一条客户消息最多保存一条机器人回复。

升级前请停止旧实例并备份数据库。正常启动会执行迁移。历史未回复且没有任务的开放工单会进入人工待办。详见[工单任务排查和回滚](docs/ticket-reply-operations.md)。

## 实时工单（V1.2）

客户页和客服待办通过带鉴权请求头的 SSE 接收变更提醒，首次打开显示最近 30 条消息，可加载更早记录。可见页面按消息 ID 补齐变更，断线期间每 2.5 秒检查更新，连接恢复后停止轮询。页面隐藏时关闭订阅，重新可见时重新同步。

退款关联、审批、执行和失败核查，以及员工停用或权限收回导致的工单释放，都会通知相关工单。事件只携带工单 ID，页面按原有权限读取最新状态。连接正常时，已打开的工单不再每 5 秒刷新。分批升级时请先更新所有后端实例，再发布前端，避免旧后端漏发通知。

反向代理需关闭事件流缓冲，读取超时应大于 35 秒。服务端每 15 秒发送心跳。迁移 0009 新增 ticket_events，记录随工单级联删除。从当前版本退回旧版会删除部分数据，请先查看[分版本回滚说明](docs/ticket-reply-operations.md)。

## 离线评测

### 本地 FAQ 双路检索

在项目根目录执行以下命令。首次安装需联网下载约 95 MB 的中文 BGE 模型与分词器，之后推理和评测均可离线运行。

~~~powershell
uv sync --frozen
uv run python -m backend.tools.download_embedding
uv run python -m backend.evaluations.compare --embedding --output output/embedding-comparison.json
~~~

安装程序锁定 `Xenova/bge-small-zh-v1.5` 的版本和 SHA-256，默认保存到 `output/bge-small-zh-v1.5`。模型文件不随 Git 或 Docker 镜像分发。自定义目录可用下载参数 `--dir`、服务变量 `FAQ_EMBEDDING_DIR` 和评测参数 `--model-dir` 指向同一目录。容器部署需要只读挂载模型目录。更换配置后重启后端。

- SQL 先限定账号与已批准状态。Dify 模式只对本地已审核 FAQ 补充结果启用双路检索，远端 Dataset 配置不变。
- BM25 使用领域同义词扩展。向量路独立检索全部符合权限的 FAQ 问题，避免关键词预筛漏掉口语化表达。问句经 NFKC 和大小写归一化后，使用 ONNX Runtime 在 CPU 上提取 512 维 CLS 向量并做 L2 归一化。每条输入最多 128 个 token，缓存文档向量，按余弦相似度精确搜索。
- 向量最低分默认为 0.65，可分别通过服务变量 `FAQ_EMBEDDING_MIN_SCORE` 和评测参数 `--min-score` 调整。型号不符的文档直接排除。两路按 `1 / (60 + rank)` 累加，保留原有精确命中与属性优先规则。
- 单次可见 FAQ 超过 2048 条时回退原排序，避免一次请求触发无界推理。未安装模型、校验失败、推理异常或设置 `FAQ_EMBEDDING_ENABLED=false` 时也使用原方案。四路对照命令要求模型有效，不会静默回退。

### 大规模 FAQ 可选 Elasticsearch 索引

默认不连接 Elasticsearch。配置 `FAQ_ES_URL` 并启用 Embedding 后，本地 FAQ 走索引，跳过上面的 2048 条限制。MySQL 仍保存原文和审核状态。Dify 的远端检索不变，本地补充仍限 `reviewed`。下方离线对照表只涵盖本地算法。

准备独立的 Elasticsearch 8.19 索引、可用的 BGE 模型和已完成迁移的数据库。先只在索引进程中设置环境变量，确保 `DATABASE_URL` 和后端一致。以下地址仅用于本机测试。生产环境请用可信 HTTPS 地址和 `FAQ_ES_API_KEY`（已编码的 API Key，不带前缀）。索引内含账号、问答分词和向量，应按知识库权限保护，应用只需要读取权限。

~~~powershell
$env:FAQ_ES_URL = "http://127.0.0.1:9200"
$env:FAQ_ES_INDEX = "customer-faq-v1"
uv run python -m backend.tools.faq_index setup
uv run python -m backend.tools.faq_index watch
~~~

- `setup` 需要建表、创建触发器和创建索引的权限。在 MySQL 或 SQLite 安装 `faq_index_events` 表和三个触发器，创建新索引，再按主键每批 128 条回填并追平变更。已有同名索引不会被覆盖。回填中断可用 `backfill` 从头幂等重跑。不要同时运行多个写入进程。
- `watch` 由进程管理器常驻运行。FAQ 新增、修改、删除时同一事务记录 ID。同步进程按最新状态写入或移除文档，整批成功才确认事件，失败退避重试。可用 `SELECT COUNT(*) FROM faq_index_events` 观察积压。需要一次性追平并刷新时，停掉常驻进程后执行 `sync`。避免直接 TRUNCATE 或修改主键。
- 初始化完成后再给后端设置相同的 URL、索引和模型目录，重启后端。查询只编码一次，通过一次 `_msearch` 并行取 BM25 和 HNSW 余弦近邻各 50 条，按账号、审核状态、来源和型号预过滤。SQL 按候选 ID 复核权限和内容指纹，再用 RRF 与属性规则排序。写入到可搜索有同步和刷新延迟，已撤审、删除或内容过期的记录在复核时会被排除。
- 正常空结果保持留空。请求异常、分片失败或模型不可用时记录 `knowledge.es_fallback` 并降级到 SQL 关键词检索，可能增加数据库负载。`FAQ_ES_TIMEOUT` 默认 2 秒。清空应用端 `FAQ_ES_URL` 并重启即可恢复原本地模式。触发器仍会记录变更，长期停用时需处理队列。更换模型、还原数据库或重建时，先切回本地模式并停止旧同步进程，换新索引名执行 `setup`。

联调验证使用临时 MySQL 8.0.37、Elasticsearch 8.19.8 和本地 BGE。在 2,053 条合成 FAQ 中，目标账号有 2,051 条已批准记录，另有 1 条仅账号大小写不同、1 条待审核。索引收录 2,052 条。关闭测试中的降级容错后，「这东西能保几年」命中目标账号的保修问答，P2027 查询命中对应型号。撤审保修问答并删除型号记录后，两条查询在索引刷新前均留空，增量同步后可命中新批准的保修问答。这项检查验证了检索和同步流程，未测十万级吞吐量或线上延迟。

### 检索对照结果

四组复用相同语料和多轮上下文解析。原有 237 条中包括 218 条有答案、19 条无答案。新增的 26 条人工编写口语题使用基础 FAQ 库，单独统计 18 条有答案、8 条无答案。两组纯检索基线不附加型号与属性规则，两组混合方案保留业务规则。

| 方案 | 原题 Top-1 | 原题 Recall@5 | 原题 MRR@5 | 原题正确留空 | 口语题 Top-1 | 口语题正确留空 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 纯 BM25 | 92.66% | 98.17% | 0.9541 | 10/19 | 9/18 | 2/8 |
| 原 BM25 + 领域概念 | 100% | 100% | 1.0000 | 19/19 | 4/18 | 8/8 |
| 纯 BGE | 97.71% | 97.71% | 0.9771 | 15/19 | 11/18 | 7/8 |
| BM25 + BGE + RRF | 100% | 100% | 1.0000 | 19/19 | 12/18 | 8/8 |

例如「这东西能保几年」在原方案中留空，双路检索首位返回「保修期限是多久？」。新增题仍有 6 条正例未命中。原题用于开发调试和阈值选择，新增题规模较小，两者仅反映离线检索表现。报告中的 `overall` 只统计原题，`paraphrases` 单列新增题，`dual_changes` 对比原方案与双路方案。计时包含查询编码，文档向量已预热，未计入数据库、网络与生成耗时。

- 在项目根目录运行 `uv run python -m backend.evaluations.run`。默认用临时 SQLite 和模拟客服，覆盖原有 17 条检索与 6 个 Agent 场景，以及 220 条合成检索和 30 条工单场景，共 273 条。另检查 2 条未发布 FAQ 是否被排除。结果用于回归比较，不代表线上模型质量。
- 检索对照：运行 `uv run python -m backend.evaluations.compare --output output/compare.json`。省略 `--embedding` 时只比较纯 BM25 与原领域概念排序，两组复用 `context.resolve`；17 条基础用例与 220 条合成用例（含多轮）中，218 条正例统计 Top1、Recall@5、MRR@5，19 条无答案用例统计拒答率。空分母记为 null。结果不代表真实流量或检索系统全链路。
- 离线回放：运行 `uv run python -m backend.evaluations.replay --samples sample.json --answers answers.json --output output/replay.json`。样本按 `question` 去重，答案数组与样本顺序一一对应。匹配只检查必含文字且不含禁用文字，属于短语匹配，不是语义评估。`--answers` 完全离线；`--live` 仅用于手动验证，会使用环境变量和临时 SQLite 内置测试知识调用配置的模型，不读取生产数据；自定义样本加 `--live` 时需显式 `--allow-reviewed`。不要上传原始客户数据。
- `backend.evaluations.run` 使用 `--output report.json` 保存分组通过数、检索首位命中率、工具参数与回复校验结果、客服请求 P50/P95 耗时和失败明细。失败时退出码非零。`--live` 仅运行基础用例，会调用配置的模型；自定义用例文件也不追加合成场景。

回放样本和答案示例，两段分别保存为 `sample.json` 和 `answers.json`：

```json
{"version":1,"samples":[{"question":"质量问题导致退货，寄回运费由谁承担？","required":"商家承担","forbidden":"顾客承担"}]}
```

```json
["退货运费由商家承担，运费险按页面说明处理。"]
```

## 知识检索、记忆与运营看板

- 本地 FAQ 在加载 BGE 后使用双路检索，未安装模型时使用 BM25 与领域概念融合。本地与 Dify 均按型号过滤并优先匹配所问属性。商品追问只从最近 6 条用户消息（含本轮）提取商品名和型号；有多个候选时提示澄清，切换到订单、物流或售后时停止沿用。Dify 单库超时或响应无效时，其他库和本地已审核 FAQ 仍可参与检索。
- 回复使用最近 20 条消息及早期对话的有限词表摘要。客户可主动选择简短或详细风格，30 天后失效，可随时清除；失效不等同于立即物理删除。
- 客户可为已结工单评分。员工看板展示时延、成功率、待处理量和评分。费用只在各轮用量与价格均完整时估算，缺失不代表免费。接口与价格配置见 [API.md](docs/API.md)。

## 员工登录与统一模型

工作台使用员工 ID 和密码登录。客户门户仍使用独立的客户凭据。首次安装时，在环境变量 `STAFF_ACCESS_JSON` 中配置一个带 `can_manage: true` 的管理员，并把 `api_key` 换成独立随机值。该值用于绑定原有身份，请保持稳定。数据库迁移完成后，在项目根目录运行以下命令为环境账号设置密码，将 `admin-1` 替换为实际员工 ID。

```powershell
uv run --frozen python -m backend.tools.staff_password --local admin-1
```

设置密码后，该账号原有 API 密钥停止接受认证。环境账号可用同一命令恢复密码。管理员在「员工与业务管理」创建员工或为既有员工重置密码，临时密码只显示一次，首次登录必须修改。新密码至少 12 位。连续 5 次登录失败暂停 5 分钟。登录令牌仅保存在当前标签页，12 小时后到期。改密、重置密码和停用账号都会撤销原有会话。

工作台和后台工单默认使用服务器环境中的模型。若要在界面保存统一配置，执行以下命令生成专用加密密钥，保存在服务端 `MODEL_ENCRYPTION_KEY` 中并重启后端。所有实例使用相同的密钥，单独安全备份，丢失后需要重新录入模型凭据。

```powershell
uv run --frozen python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

管理员在「接入配置」填写服务商、模型 ID 和模型 API Key，测试连接后保存。配置加密存入数据库，对后续聊天、总结、质检、追问和后台工单生效。普通客服无需配置。恢复服务端配置会清除数据库中的覆盖配置。旧版本浏览器里的个人密钥不会自动导入。

## 自定义模型服务商

本机开发时，在 `.env.local` 设置 `CUSTOM_LLM_MANUAL_URLS=True`，留空 `CUSTOM_LLM_BASE_URLS`，使用 `scripts/start_workbench.ps1` 重启后端。手填公网 HTTPS 地址仅在开发环境且后端绑定 `127.0.0.1` 时开放。连接时会检查域名解析结果，并使用校验过的公网 IP 建立 TLS 连接。

生产环境由管理员在服务端配置允许的地址，多个地址用逗号分隔。只要配置了非空列表，本地也会限制为列表中的地址。保存后重启后端：

```dotenv
CUSTOM_LLM_BASE_URLS=https://llm.example.com/v1,https://gateway.example.com/openai/v1
```

管理员打开 **接入配置**，选择 **模型服务商 → 自定义服务商**，输入或选择 API Base URL，填入模型 ID 和该服务的 API Key，再点 **测试连接 → 保存并使用**。可粘贴完整的 `/chat/completions` 地址，系统会自动去掉该后缀。仅兼容 OpenAI 格式的 Chat Completions 接口，不支持只提供 Responses API 的服务。

只应填写组织信任的公网 HTTPS 地址。模型输入及工具上下文可能被发送给该服务商。更改地址会清空表单中的模型密钥。自定义请求不跟随重定向、不使用进程的代理环境变量。生产环境仍应限制出站网络访问。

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

### 补充订单与结单复盘

新建对话时没有填写订单号，客户可在原会话点「补充关联订单」，认领后的负责客服也可代为关联。系统核对订单归属后通知双方，订单一经绑定不可覆盖，已结单不能补绑。若 AI 仍在生成回复，将用新的订单信息重新处理当前消息。使用本地业务数据源时，负责客服可继续在原工单申请退款。

结单时系统在本地逐条检查 AI 和人工回复，客户说出的风险词不算客服违规。打开「客服待办 → 已结单」即可查看评分、两类回复数量、风险词和修改建议。点击风险项定位原消息；若消息较早，先加载更早消息。规则检查不消耗模型额度，也不代表语义判断。

在「提取 FAQ」中选择客户问题和后续回复，核对脱敏预览后提交。每张工单只保留一条待审核或已发布的候选，拒绝后可以重新提取。审核员从「售后待办 → 前往审核」编辑、去除个案信息后再批准发布。返回工单点击「刷新复盘」查看结果。候选仅在审核发布后参与对应客户账号的知识检索。

### 客户对话与人工工单

客户从 `/customer` 进入，客服在 `/workbench` 的「客服待办」认领和处理工单。客户可以新建对话并选填订单号，服务端会验证订单归属。AI 先接待，客户也可以随时转人工。员工认领后，由该员工回复和结单。消息、工单状态、负责人以及结单时间会保存在数据库中，客户可以重新打开历史对话查看结果。

认领工单后，「智能客服助手」会在接管和收到新客户消息时生成交接摘要、意图、情绪、处理建议、风险提醒和回复草稿。它复用管理员配置的模型，读取最近 12 条对话（每条最多 500 字，过滤常见联系方式与标识符）、订单关联情况和退款状态。选择「更简洁」或「更温和」时会一并处理当前人工回复，未填写时使用建议草稿。模拟模式未配置共享模型、模型超时或返回异常时，面板会标明「本地建议」。点击「采用草稿」只会填入人工回复框，仍需客服确认发送。助手不会执行退款或结单。

在 `.env.local` 中配置两个入口的访问密钥。同一个客户账号必须包含在至少一位客服的授权范围中，每位客服使用不同的 ID。下面的值是占位符，使用时替换为两个独立的随机密钥。

```env
STAFF_ACCESS_JSON=[{"id":"admin-1","api_key":"replace-with-random-staff-key","accounts":["100000"],"can_manage":true}]
CUSTOMER_ACCESS_JSON=[{"account_id":"100000","api_key":"replace-with-random-customer-key"}]
```

在「客服待办」输入客户账号、订单号、工单号或标题即可搜索。可按「我的工单」「待认领」「有未读」「已加急」筛选。待处理列表优先显示加急工单，其次优先显示等待人工认领的工单。每名客服单独记录已读进度。工单详情在可见页面加载到最新客户消息后自动标为已读。

客户转人工、AI 接待失败转人工或员工主动接管时开始计时。等待满 15 分钟显示超时提醒。追加消息、添加备注、加急或转交不会重置已有计时。人工回复后停止计时，客户再次发言或工单再次转交后重新开始。提醒只在浏览器内计算，不会自动发消息或改派工单。

负责人可以加急、写内部备注，或选择有该客户权限的在职同事并填写原因转交。授权员工能查看最近 50 条备注和转交记录。客户对话、智能客服助手和 FAQ 提取都不读取内部备注。切换工单时，当前待办页会暂存每单的回复、退款原因和备注草稿；成功转交、结单、刷新页面或离开待办后清除。

启动工作台时运行 `alembic upgrade head`，当前工单迁移版本为 `0016_ticket_runs`。客服使用员工账号和密码登录。正式环境使用服务端模型配置和实际业务数据，工单状态和消息保存在同一个数据库。

### AI 回复复核

打开「客服待办」中的工单，在对话下方展开「AI 回复复核」。每条 AI 原答配对其前一条客户提问。可翻看更早的回复，也可以只看待纠正项。面板按需读取当时保存的记录，无需再次调用模型或重新检索。检索到的资料仅供核对，无法证明模型采用了某段内容。业务工具只展示名称和结果状态。

工单负责人、结单人或有该客户权限的 FAQ 审核员可标记「有帮助」，也可以选择「需要纠正」，填写问题类型和修正建议。其他有该客户权限的员工可以查看。待处理和已结单列表都能筛选「AI 待纠正」。两人同时修改同一条回复时，后提交的人需要重新加载最新记录。

修正建议仅在员工端保存。当前负责人点击「填入回复」后可继续编辑并手动发送。点击「标记已处理」只结束跟进，保留建议供复盘。复核不会改写原答、发布 FAQ 或训练模型。

审核员在「客服待办」打开工单，展开「AI 回复复核」，只对已处理（resolved）的原 AI 答复生成评测样本。操作顺序为：客服待办 > AI 回复复核 > 已处理 > 生成评测样本。生成时可改写已脱敏的问题，填写必含片段与禁用片段，确认不含个人信息后下载样本。样本不写入数据库，不改写原答复，也不会自动训练或调用模型。

### AI 执行轨迹

员工在工单内展开「AI 执行轨迹」，按需读取每次自动回复的执行记录，可翻页或刷新。记录展示各阶段用时、知识命中与记忆使用、工具调用、Token、估算费用、异常和模拟标识。接口只返回白名单字段，不含模型名、提示词、回复原文、工具参数或工具输出。

状态显示成功只表示本次执行已完成，不保证消息已发送。非流式请求没有首字耗时；用量或价格缺失时显示未知，不代表免费。阶段耗时可能重叠，不能相加。旧记录没有关联的问题或尝试次数时不按时间猜测。失败的执行不保证都有记录。轨迹不是模型的推理过程。

### 员工与业务管理

给 `STAFF_ACCESS_JSON` 中指定的管理员账号加上 `"can_manage":true`，并将数据库迁移至最新版本。管理员登录后可以在「员工与业务管理」创建员工、修改客户权限、停用或启用账号、重置密码。普通客服处理授权客户的工单，主管还可以审批退款和审核 FAQ。停用或收回权限后，受影响的工单自动回到人工待办。服务仅保存加盐密码哈希和会话令牌摘要。通过环境配置的账号在服务端配置文件中维护。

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
客户确认退款及订单号
    -> Agent 创建退款申请（pending_approval）
    -> 人工批准（approved）
    -> 执行退款（executed）
    -> 订单状态更新为“已退款”
```

如果人工拒绝，申请进入 `rejected`，订单保持原状态；如果执行前未完成人工批准，接口会拒绝执行。执行过程出现业务错误时，应保留失败原因并进入人工处理流程。

仅在未启用员工身份的旧版 API 模式下，批准、拒绝和执行退款需要审批人密钥（`REFUND_APPROVER_KEYS`），普通业务密钥（`API_KEYS`）调用这三个接口会返回 403。配置了 `API_KEYS` 但没有配置审批人密钥时，退款操作对所有调用方关闭；两者都为空时视为本地开发，接口不做鉴权，启动时会输出告警日志。详见 [API.md](docs/API.md#refund-approval-flow)。

员工登录后，审批权限取自当前员工身份，无需单独填写审批密钥。

多人使用的环境配置 `STAFF_ACCESS_JSON`，为每位客服绑定独立密钥、可访问的客户账号和审核权限。启用后，退款记录会写入实际客服 ID。详见 [客服身份和授权](docs/API.md#staff-access)。

## MySQL 与 Dify 分工

- MySQL：保存结构化业务数据，包括商品、订单、物流、会话、消息、工具调用、质检记录和 FAQ 候选。
- Dify：保存可检索的知识库文档，适合放商品说明、售后政策、活动规则和客服问答资料。
- 当前项目默认可以使用 MySQL 本地数据运行；切到 Dify 时，需要在 `.env.local` 中配置 `KNOWLEDGE_PROVIDER=dify`、`DIFY_API_KEY` 和 Dataset ID。

启用 Dify 后，系统先校验文档归属，再合并商品和 FAQ 的候选片段。默认过滤低于 `DIFY_CONTEXT_MIN_SCORE=0.45` 的结果，按问题相关度排序、去重，最多保留 `DIFY_CONTEXT_LIMIT=4` 条。只含问题标题、关键词的片段会被跳过。问题中有 X1、X2 这类型号时，入选片段须包含对应型号。已审核的本地 FAQ 单独补充，不占这四个名额。

聊天请求省略 `support_functions` 时使用默认功能，传入 `[]` 时关闭订单、物流和退款工具。单独咨询退货流程或凭证时，客服提供办理指引。顾客在工单里要求办理退款时，客服会引导转人工。工作台启用退款后，当前用户消息必须单独写「确认退款 ORD-2」或「confirm refund ORD-2」（替换为实际订单号）。模拟客服、默认 SDK 和 OpenAI 兼容接口均校验账号与订单，本轮最多提交一次待人工审核的申请，历史确认不生效。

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

启动脚本会加载 `.env.local` 并执行数据库迁移。首次启动后按照「员工登录与统一模型」初始化管理员密码。在 CodeG 终端中只启动后端可用 `.\scripts\start_workbench.ps1 -BackendOnly`，同时启动前后端且不打开浏览器可用 `.\scripts\start_workbench.ps1 -NoBrowser`。后端默认监听本机 8090 端口，修改 `_FAAS_RUNTIME_PORT` 后需重启 Vite 以更新代理。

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
- `POST /api/chat`：工作台对话。默认返回 JSON；传 `stream: true` 时返回 NDJSON 增量流（`delta`、`done`、`error`），前端中断后保留已收到内容且不会自动重试。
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
- MySQL 迁移已到 `0016_ticket_runs`，空库可以从头执行 `alembic upgrade head`。
- MySQL 启动数据脚本支持非破坏式补齐和手动重置。

需要注意：真实 AI 对话依赖有效的模型 API Key、模型名和知识库配置。使用占位环境变量时，`/api/chat` 可能返回模型配置错误，这是预期的配置问题，不是前端或数据库启动问题。

## 部署说明

项目以本地 MySQL + 本地前后端启动为部署方式，按上面「本地启动」的步骤运行即可。

正式环境使用 Docker Compose 构建并启动 MySQL、迁移任务与应用。首次部署、升级、HTTPS 入口和验收见 [正式部署说明](docs/production_delivery.md)。数据保护和故障恢复见 [MySQL 备份恢复手册](docs/mysql_backup.md)。
