# Customer Service Agent API

This backend exposes a customer-service agent API that can be used by a web UI,
CRM, mini program, or third-party customer-service platform.

## Base URL

Local default:

```text
http://127.0.0.1:8080
```

If port 8080 is occupied, set `_FAAS_RUNTIME_PORT` before starting the service.

## Switch LLM Provider

### Staff sessions and shared model

After migration, initialize environment-defined accounts with `python -m backend.tools.staff_password USERNAME` in the server environment. For a local checkout, add `--local`. Password-enabled accounts no longer accept legacy API keys.

- `POST /api/auth/login` accepts JSON with `username` and `password` and returns `token` and `staff`. Send the token in `X-Staff-Session` for subsequent staff requests, including ticket events. Sessions expire after 12 hours.
- `GET /api/auth/me` returns the current staff ID, account scopes, permission flags and `must_change`.
- `POST /api/auth/password` takes `current_password` and `new_password` (12–256 characters), revokes prior sessions and returns a fresh login response. Temporary passwords only allow profile, password and logout operations.
- `POST /api/auth/logout` revokes the current session.

Only managers can access model settings in staff mode. The server encrypts the configuration using `MODEL_ENCRYPTION_KEY` (a Fernet key) and applies it to chat, summaries, quality checks, follow-up questions and ticket jobs. Ordinary requests cannot override it.

- `GET /api/llm/providers` lists providers, address policy and current model metadata without credentials.
- `POST /api/llm/test` probes a draft or the saved configuration. A real probe can incur a provider charge.
- `PUT /api/llm/config` saves a draft. Supply `X-LLM-Provider`, `X-LLM-Model`, `X-LLM-API-Key`, and for custom providers `X-LLM-Base-URL`. Use HTTPS and redact these headers and session tokens in proxy logs.
- `DELETE /api/llm/config` restores server environment defaults for everyone.

### Server defaults

The backend supports three modes:

```env
MOCK_MODE=True
```

Runs fully local mock responses.

```env
MOCK_MODE=False
LLM_PROVIDER=volcengine
```

Uses the original VolcEngine Ark integration.

```env
MOCK_MODE=False
LLM_PROVIDER=deepseek
DEEPSEEK_API_KEY=your_deepseek_api_key
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseekv4pro
```

Uses a DeepSeek/OpenAI-compatible chat completions API. If your provider exposes
`deepseekv4pro` under a different model ID, change only `DEEPSEEK_MODEL`.

The current DeepSeek path uses the model for chat, summary, quality inspection,
and next-question generation.

```env
MOCK_MODE=False
LLM_PROVIDER=zhipu
ZHIPU_API_KEY=your_zhipu_api_key
ZHIPU_BASE_URL=https://open.bigmodel.cn/api/paas/v4/
ZHIPU_MODEL=glm-5.2
```

Uses Zhipu AI's OpenAI-compatible API. `ZAI_API_KEY` is also accepted as an
alias for `ZHIPU_API_KEY`.

DeepSeek and Zhipu chat responses also support OpenAI-compatible tool calling
for:

- `order_check`
- `pack_track`
- `order_refund`

Tool execution details are returned in `bot_usage.action_details`, so the web UI
can show order, logistics, refund, and knowledge-base results in the right panel.

## Refund Approval Flow

The `order_refund` tool creates a request for manual approval. It does
not directly mark an order as refunded. The workbench requires an enabled
refund function and a complete current user message of `确认退款 ORD-2` or
`confirm refund ORD-2` (replace `ORD-2` with the exact, case-sensitive order ID).
The backend verifies the order for the current account and permits at most
one submission per turn. Historical messages do not authorize a new request.

```text
pending_approval -> approved -> executed
pending_approval -> rejected
```

Only `executed` updates the order to `已退款`. An execution attempt before
approval returns a conflict and leaves the order unchanged.

```http
GET /api/refunds/{refund_id}?account_id=100000
POST /api/refunds/{refund_id}/approve
POST /api/refunds/{refund_id}/reject
POST /api/refunds/{refund_id}/execute
```

Approval and execution requests must include the account ID in the JSON body
(there is no default; a missing or empty value returns 422):

```json
{
  "account_id": "100000"
}
```

Approve, reject, and execute require a refund approver key, separate from the
general business keys:

```env
API_KEYS=key_for_agent_workbench
REFUND_APPROVER_KEYS=key_for_refund_reviewer
```

- A request with a key from `REFUND_APPROVER_KEYS` is accepted.
- A request with a key that is only in `API_KEYS` returns `403 RefundApproverRequired`.
- A request without a valid key returns `401`.
- If `API_KEYS` is set and `REFUND_APPROVER_KEYS` is empty, refund actions are
  denied for every caller.
- If both are empty (local development), refund actions are open, and the
  server logs an `auth.disabled` warning at startup.

Approver keys are also accepted on the other business endpoints, so a reviewer
can read conversations and refund details with the same key.
Configuring only `REFUND_APPROVER_KEYS` also enables authentication on every
business endpoint. Anonymous and invalid-key requests return `401`.
The legacy chat endpoint uses the same authentication as `/api/chat` and accepts
only `POST` requests (including when `stream` is true).

Each action records who performed it in `approved_by`, `rejected_by`, or
`executed_by` (a failed execution also sets `executed_by`). The value is a key
fingerprint such as `key:88ae5c094a5c` (the first 12 hex characters of the
key's SHA-256), never the key itself. With auth disabled the value is
`anonymous`. When `BUSINESS_DATA_PROVIDER=http`, the same value is forwarded to
the business API as the `X-Refund-Actor` header.

The UI displays `pending_approval` as “待人工确认”, `approved` as “已批准，待执行”,
and `executed` as “退款已完成”. A rejected or failed request must not update
the order status.

## Switch Knowledge Base Provider

Legacy compatibility with VolcEngine Knowledge Base:

```env
KNOWLEDGE_PROVIDER=volcengine
COLLECTION_NAME=your_product_collection
FAQ_COLLECTION_NAME=your_faq_collection
```

To use Dify instead:

```env
KNOWLEDGE_PROVIDER=dify
DIFY_API_KEY=your_dify_api_key
DIFY_BASE_URL=https://api.dify.ai/v1
DIFY_DATASET_ID=your_product_dataset_id
DIFY_FAQ_DATASET_ID=your_faq_dataset_id
DIFY_TOP_K=5
DIFY_RETRIEVAL_TIMEOUT_SECONDS=5
DIFY_CONTEXT_MIN_SCORE=0.45
DIFY_CONTEXT_LIMIT=4
DIFY_SCORE_THRESHOLD_ENABLED=False
DIFY_SCORE_THRESHOLD=0
```

`DIFY_DATASET_ID` is used for product knowledge retrieval. `DIFY_FAQ_DATASET_ID`
is used for FAQ retrieval. If you only have one Dify dataset, set
both variables to the same dataset ID.

After ownership checks, the backend ranks product and FAQ excerpts together.
The default minimum score is 0.45. If the upstream score threshold is enabled,
the higher of the two thresholds applies. Records without scores need an exact
phrase or at least two matching terms. The backend skips index entries and
unmatched model numbers, removes duplicates, and keeps up to four Dify excerpts.
Locally reviewed FAQs are added separately. The model receives the text, while
the retrieval trace retains document IDs and scores.

For implicit product questions, local FAQ and Dify retrieval use the nearest
unambiguous product name or model from the last six user messages, including
the current one. Supply previous turns in `history` on the business chat API.
Only the extracted references and current question are sent to retrieval.
An ambiguous follow-up produces a `context_clarification` trace instead of
retrieving guesses. A timeout or malformed response from one Dify dataset
does not discard the other dataset or locally reviewed FAQs.

### Dify document ownership

Create string metadata fields named `account_id` and `visibility` on the FAQ
dataset. The direct Dify import helper creates missing fields and assigns `account_id` to the
request's account and `visibility=private`. A save fails if metadata cannot be
assigned; an unlabelled document cannot enter FAQ retrieval.

For existing documents, set metadata in Dify before enabling them:

- Private FAQ: `account_id` must exactly match the requesting account.
- Shared FAQ or policy: set `visibility=public` and remove the `account_id`
  metadata field from that document. A foreign, empty, null or conflicting owner
  is never overridden by public visibility.
- File names and `account_id:` lines inside document text are not trusted ownership.

FAQ retrieval sends metadata conditions inside `retrieval_model` and checks
returned document metadata again before including chunks in prompts or responses.
Unlabelled FAQ documents are excluded. If both dataset IDs are the same, retrieval
runs once using this strict policy. A separate product dataset is treated as
shared catalog content when ownership/visibility metadata is absent; it must not
contain unlabelled private documents. Documents with an explicit foreign owner
are excluded from either dataset. Empty account scope returns no knowledge.

## Business Data

Order lookup, logistics lookup, and refund handling now read from MySQL by
default. In production mode, initialization and order reads never create demo
data. `MOCK_MODE=True` or `BUSINESS_DATA_PROVIDER=mock` explicitly enables runtime
demo seeding; use a separate demo database. The `tools.seed_mysql_data` CLI is an
explicit operation for populating demo data regardless of the runtime mode.

Tracking lookup by order ID or tracking number must resolve an order owned by
the requested account. Unknown and foreign tracking numbers return the same
not-found result; pending/refunded order restrictions apply to both forms.

To connect a real business system, expose an HTTP API and set:

```env
BUSINESS_DATA_PROVIDER=http
BUSINESS_API_BASE_URL=https://your-business-api.example.com
BUSINESS_API_KEY=your_business_api_key
BUSINESS_API_TIMEOUT=8
```

The HTTP adapter expects these endpoints:

```http
GET /orders?account_id=100000
GET /orders/{order_id}?account_id=100000
GET /orders?account_id=100000&product=product_name
GET /tracking?account_id=100000&order_id=order_id&tracking_number=tracking_number
POST /refunds
GET /refunds/{refund_id}?account_id=100000
POST /refunds/{refund_id}/approve?account_id=100000
POST /refunds/{refund_id}/reject?account_id=100000
POST /refunds/{refund_id}/execute?account_id=100000
```

`POST /refunds` receives:

```json
{
  "account_id": "100000",
  "order_id": "order_id",
  "reason": "customer refund reason"
}
```

The adapter sends `Authorization: Bearer BUSINESS_API_KEY` when
`BUSINESS_API_KEY` is configured.
Refund detail, approval, rejection and execution all use this same provider.
Action requests also forward `X-Refund-Actor`. Remote `404` and `409` responses
remain not-found and conflict responses; transport failures and other upstream
errors return `502`. Upstream error bodies are not exposed or copied into logs.

## Observability

When `LOG_TO_STDOUT=False` (default), the backend writes structured JSON-line
logs to `<LOG_DIR>/app.log` (default: `logs/app.log`). When `LOG_TO_STDOUT=True`
(the container default), the application logger writes only to stdout.

You can configure logging with:

```env
LOG_LEVEL=INFO
LOG_DIR=./logs
LOG_TO_STDOUT=False
```

Every HTTP response includes an `X-Request-ID` header. Use that value to find the
matching `http.request` event in `logs/app.log` or container stdout logs.

Important log events:

- `http.request`: request path, status code, and duration
- `chat.request`: account, conversation, provider, stream flag, message count
- `knowledge.retrieval`: knowledge provider, duration, hit count
- `knowledge.dify_retrieve`: Dify dataset retrieval duration and hit count
- `llm.openai_compatible_round`: DeepSeek/Zhipu compatible API round timing
- `llm.openai_compatible_complete`: total compatible provider timing
- `llm.volcengine_chat` / `llm.volcengine_stream`: VolcEngine timing
- `tool.execute`: OpenAI-compatible tool execution timing
- `business_service.call`: mock or HTTP business data call timing
- `faq.save`: FAQ save timing and target provider

Sensitive fields whose names contain `key`, `token`, `secret`, or
`authorization` are filtered from structured logs.

## Health Check

```http
GET /v1/ping
```

Expected response:

```json
{}
```

The service also exposes deployment-friendly health endpoints. These endpoints
are public even when `API_KEYS` is enabled.

```http
GET /health
```

Response:

```json
{
  "status": "ok",
  "service": "customer-service-agent"
}
```

```http
GET /ready
```

Response:

```json
{
  "status": "ready",
  "checks": {
    "conversation_store": true
  }
}
```

`conversation_store` runs a `SELECT 1` against the configured database on every
call, so it reports real connectivity.

The workbench is served at `GET /workbench` from `frontend/dist` (build it with
`npm run build`). `/` and `/demo` redirect there. If the frontend has not been
built, `/workbench` returns 503 with build instructions.

## Standard Business APIs

These endpoints provide a simpler business-facing shape. The legacy
`/api/v3/bots/chat/completions/*` paths remain available for compatibility.

Optional API key auth can be enabled for standard `/api/*` business endpoints:

```env
API_KEYS=key_for_crm,key_for_mini_program
```

When `API_KEYS` is set, pass either header:

```http
X-API-Key: key_for_crm
```

or:

```http
Authorization: Bearer key_for_crm
```

### Product List

```http
GET /api/products
```

Response:

```json
{
  "products": [
    {
      "name": "product name",
      "description": "product description",
      "cover_image": "tos://..."
    }
  ],
  "total": 10
}
```

### Chat

```http
POST /api/chat
```

Request:

```json
{
  "message": "Please recommend a product for my car.",
  "account_id": "100000",
  "conversation_id": "conv_xxx",
  "support_functions": ["order_check", "package_track", "order_refund"],
  "product_list": ["product name"],
  "history": [
    {
      "role": "user",
      "content": "Previous question"
    }
  ],
  "model": "customer-service-agent",
  "stream": false
}
```

Only `message` is required. If `conversation_id` is omitted, the backend creates
a new stored conversation.

Omitting `support_functions` enables the default set. Passing `[]` disables
order, tracking and refund tools. Shipping queries can use `order_check` to
identify the order. Recognized return policy questions suppress refund requests
and allow explicitly requested lookups. Customer tickets never expose the
refund tool. The [confirmation rule](#refund-approval-flow) applies to mock,
default SDK and OpenAI-compatible workbench chats.

Response:

```json
{
  "conversation_id": "conv_xxx",
  "answer": "Assistant reply",
  "metadata": {
    "conversation_id": "conv_xxx"
  },
  "bot_usage": {
    "action_details": []
  }
}
```

Set `stream` to `true` to receive newline-delimited JSON (`application/x-ndjson`) from the same chat request. Each line is one of `delta`, `done`, or `error`:

```json
{"type":"delta","text":"逐步生成的文本"}
{"type":"done","response":{"conversation_id":"conv_xxx","answer":"完整回复","metadata":{},"bot_usage":null}}
{"type":"error","message":"回复中断，请核对会话记录。"}
```

Append each delta and use `done.response.answer` as the final value. If the connection is interrupted, the workbench keeps received partial text and does not automatically retry the business request. The response sets `Cache-Control: no-store` and `X-Accel-Buffering: no`.

### Staff Access

Set `STAFF_ACCESS_JSON` to a nonempty JSON array to enable individual credentials.
Only legacy accounts without a password accept `X-API-Key` or `Authorization: Bearer …`.
Each entry grants access to the exact account IDs listed in `accounts`. The two
optional permission flags default to `false`.

```json
[
  {
    "id": "staff-42",
    "api_key": "replace-with-a-unique-random-key",
    "accounts": ["100000", "100001"],
    "can_approve_refunds": true,
    "can_review_faq": true
  }
]
```

In this mode, individual credentials replace `API_KEYS` and
`REFUND_APPROVER_KEYS`. A valid staff key outside its customer scope receives
`403 AccountAccessDenied`. The active session supplies approval permissions. The backend records the staff ID in refund audit fields.
The legacy chat API scopes access using `metadata.account_id`.

### Staff administration and business import

Set `can_manage: true` on a bootstrap staff entry in `STAFF_ACCESS_JSON`. Only this privileged role can use the following endpoints. Creating an employee in a manager session returns a temporary password once. Role and account changes take effect on subsequent requests. Tickets outside a modified employee's scope return to the human queue. When a bootstrap administrator is configured, customer scopes can be assigned through the employee directory after startup.

| Endpoint | Contract |
| --- | --- |
| `GET /api/admin/staff` | List managed staff and their roles, account scopes and enabled status. |
| `POST /api/admin/staff` | Create using `id`, `role` (`agent` or `supervisor`) and `accounts`. Returns `staff` and `temporary_password` in session mode. |
| `PATCH /api/admin/staff/{id}` | Update any of `role`, `accounts` or `enabled`. |
| `POST /api/admin/staff/{id}/reset-password` | Return a temporary password and revoke all sessions. |
| `POST /api/admin/staff/{id}/rotate-key` | Rotate a legacy integration key. This cannot enable key login for password users. |
| `POST /api/admin/business/import` | Import a JSON batch into the local MySQL business data source. Returns counts per collection. |

Example import request:

```json
{
  "products": [{"language":"zh","name":"车载收纳盒","description":"折叠收纳盒","cover_image":""}],
  "orders": [{"order_id":"ORD-100","account_id":"100000","status":"shipped","product_name":"车载收纳盒","tracking_number":"TRACK-100"}],
  "tracking_events": [{"tracking_number":"TRACK-100","event_time":"2026-12-06T09:00:00+08:00","status":"已发货","location":"仓库","description":"已交承运方"}]
}
```

Each collection is optional. Tracking events must refer to a number associated with an order in the database or the same batch. IDs keep their original ownership. A conflict rolls back the entire batch.

### Customer and staff tickets

The customer portal at `/customer` uses `X-Customer-Key` from `CUSTOMER_ACCESS_JSON`. The API derives the customer account from the key. Staff ticket endpoints require a personal `STAFF_ACCESS_JSON` credential with the ticket account in its allowed scope.

| Endpoint | Purpose |
| --- | --- |
| `POST /api/customer/tickets` | Create a ticket with `message` and optional `order_id`. The request returns the persisted ticket while the AI reply is generated. |
| `GET /api/customer/tickets` and `GET /api/customer/tickets/{id}` | List the customer's tickets and read messages. |
| `POST /api/customer/tickets/{id}/messages` | Save another customer message. Send a JSON body with `message`. |
| `POST /api/customer/tickets/{id}/handoff` | Request a human agent. |
| `GET /api/support/tickets?status=active` | Use `status=closed` for completed work. Filter with `view=all`, `mine`, `waiting`, `unread`, `urgent` or `needs_fix`. The optional `q` matches a literal substring of an order ID, account ID, ticket ID or title (100 characters maximum). Filters apply before pagination. |
| `GET /api/support/tickets/{id}/ai-review` | Returns `items`, `has_more`, `can_review` and `can_export` (`staff.can_review_faq`). AI answers are ordered newest first. Use an exclusive `before_id`, `limit` (1–20, default 10) and `only_open=true` to restrict the result to outstanding corrections. |
| `POST /api/support/tickets/{id}/ai-review/{message_id}` | Submit a private assessment of an AI answer. Requires the current assignee, the staff member who closed the ticket, or an authorized FAQ reviewer. |
| `POST /api/support/tickets/{id}/ai-review/{message_id}/sample-preview` | With `{"revision":2}` (the current feedback revision), return redacted `question` and `correction` for a resolved AI reply. |
| `POST /api/support/tickets/{id}/ai-review/{message_id}/sample` | Build one downloadable evaluation sample from `revision`, `question`, `required` and `forbidden`. |
| `GET /api/support/tickets/{id}/runs` | Returns AI execution runs for this ticket, newest first. Use `limit` (1–20, default 10) and an optional exclusive `before_id` cursor. Staff-only; customer credentials return 401 and a ticket outside the account scope returns 404. |
| `POST /api/support/tickets/{id}/read` | Send `{"message_id":12}` for a customer message in this ticket. Returns the employee's furthest read message ID. |
| `POST /api/support/tickets/{id}/priority` | The assignee sets `{"priority":"urgent"}` or `{"priority":"normal"}`. |
| `POST /api/support/tickets/{id}/notes` | The assignee saves private `content` (1–1000 characters). Staff detail and message pages include the latest 50 notes and transfer records, newest first. |
| `GET /api/support/tickets/{id}/team` | Returns eligible `staff_ids` to the current assignee. Excludes the caller, disabled staff and staff outside the customer's scope. |
| `POST /api/support/tickets/{id}/transfer` | Send `staff_id` and a `reason` (1–300 characters). Rechecks both employees and the current assignment, records the handoff, and resets the recipient's read cursor in one transaction. |
| `GET /api/support/tickets/{id}` | Read a ticket and see staff attribution. |
| `POST /api/support/tickets/{id}/claim` | Claim and take over the ticket. |
| `POST /api/support/tickets/{id}/messages` | Reply as the assigned staff member. Send a JSON body with `message`. |
| `POST /api/support/tickets/{id}/close` | Close the ticket as its assigned staff member. |
| `POST /api/customer/tickets/{id}/order` | Bind a verified order to the customer's nonclosed ticket with `{"order_id":"..."}`. |
| `POST /api/support/tickets/{id}/order` | Same request, restricted to the currently assigned staff member. |
| `GET /api/support/tickets/{id}/review` | Staff-only closed ticket rule report and latest FAQ candidate ID/status. |
| `POST /api/support/tickets/{id}/faq-preview` | Preview a redacted pair using `{"question_id":12,"answer_id":15}` from the same closed ticket. |
| `POST /api/support/tickets/{id}/faq` | Submit the same IDs for review. Returns candidate ID/status. No direct publication. |

Staff queue rows include `priority`, `waiting_since` (Unix seconds or null), `unread_count` and `latest_customer_id`. Active tickets sort by urgent priority, then waiting status, then recent activity. The priority, note and transfer endpoints return the updated staff ticket. A stale assignment or unavailable recipient returns 409. A ticket outside the employee's account scope returns 404. Customer responses omit queue metadata and private records.

Staff queue rows also include `review_pending`, the number of open AI corrections on that ticket. Each review item pairs the preceding customer question with the original AI answer and its stored evidence. Evidence includes up to five redacted knowledge excerpts and up to twelve tool names and result states. Retrieved text does not establish that the model used it. Missing records produce `unknown`.

Submit `{"verdict":"needs_fix","reason":"business","comment":"核对物流进度","revision":0}` to flag a reply. The allowed reasons are `knowledge`, `business`, `wording` and `other`. Corrections require a trimmed comment of 1–500 characters. For `useful` or `resolved`, send only the verdict and revision. Use revision 0 for the first assessment and the returned revision thereafter. A stale revision or invalid transition returns 409. Only an outstanding correction can be resolved. Resolution preserves the reason and comment. A resolved reply can be flagged again. The record stores the latest author and update time. Feedback never writes to customer messages, agent memory or FAQ candidates.

Only a resolved AI reply with a stored feedback record can produce an evaluation sample. Both sample endpoints repeat the feedback permission, ownership and revision checks. A staff member without FAQ review permission receives 403, a ticket outside the reviewer's staff account scope returns 404, and an unresolved reply, invalid transition or stale revision returns 409. Send `{"revision":2}` (the current feedback revision) to the preview endpoint to receive `question` and `correction` after redaction. The sample endpoint accepts `question` (1–500 characters), `required` (1–100 characters; one contiguous phrase that must appear) and `forbidden` (0–100 characters; may be empty), all valid after trimming. `required` must not contain a non-empty `forbidden`. Invalid input returns 422. Each successful call returns one sample as a downloadable JSON attachment:

```json
{"version":1,"samples":[{"question":"...","required":"...","forbidden":"..."}]}
```

Neither endpoint writes to the database, edits the original answer, or trains or calls a model.

`GET /api/support/tickets/{id}/runs` reads stored runs on demand and sets `Cache-Control: no-store`. Runs are ordered by descending `id`; `before_id` is exclusive, so the next page contains lower IDs. Each run exposes only whitelisted fields:

```json
{
  "items": [
    {
      "id": 128,
      "created_at": 1766000000,
      "status": "ok",
      "duration_ms": 3210,
      "first_token_ms": 480,
      "input_tokens": 1200,
      "output_tokens": 180,
      "cost_cny": 0.0042,
      "question_id": 912,
      "attempt": 1,
      "stages": [
        {"name": "memory", "duration_ms": 12, "used": true},
        {"name": "retrieval", "duration_ms": 180, "hits": 3},
        {"name": "model", "duration_ms": 2800, "ok": true}
      ]
    }
  ],
  "has_more": true
}
```

`status` is one of `ok`, `empty`, `error`, `interrupted` or `unknown`. `stages[].name` is one of `memory`, `retrieval`, `model`, `order_check`, `pack_track`, `package_track`, `order_refund`, `tool` or `mock`. The optional `ok`, `hits` and `used` fields are stage-specific. `hits` reports matched knowledge entries and `used` reports recorded memory use; neither proves the model relied on the content. All durations are milliseconds; `created_at` is Unix seconds.

A run recorded as `ok` does not guarantee that a reply was stored or sent. Non-streaming calls return `null` for `first_token_ms`. Missing usage or pricing returns `null`, not zero. Stage durations may overlap and need not sum to `duration_ms`. A historical run without a linked question or attempt keeps `question_id` and `attempt` null; the API does not infer them from time. Failed executions may leave no record. Responses omit model names, prompt or reply text, tool arguments and tool outputs; they are not a reasoning trace.

Order linking returns the refreshed ticket. An identical link is idempotent on an active ticket. Replacing an order or linking after closure returns 409. A new link invalidates the outstanding AI job lease, if any. Ticket reads remain separate from ordinary chat history.

Closing a ticket records a local rule review in the same transaction. Old tickets are evaluated on read. The report counts AI and staff replies separately and returns at most 20 highest-severity hits with message IDs and reply-relative offsets. FAQ submission reads the original customer question and later AI/staff reply on the server, redacts common identifiers and limits text to 100/500 characters. The candidate score uses the current rating, or a neutral 3 when unrated (never written to customer ratings). A pending or published candidate is reused on retry. Rejected candidates may be replaced by a new submission.

Lists support `offset` and `limit`. Ticket detail includes `id`, `status`, `order_id` and `messages`. The possible statuses are `open`, `waiting`, `assigned` and `closed`. The final three states prevent the AI from adding a reply. Late AI results are discarded if a staff member takes over, a handoff is requested, or a newer customer message arrives. Closed tickets remain available to read and reject new messages.

For open tickets, a successful message submission persists the customer message and its reply job in one transaction. The response does not guarantee that generation has finished. Fetch the ticket again to see the reply or a transition to `waiting` with `handoff_reason` set to `agent_unavailable`. A newer customer message supersedes unfinished replies. Messages sent while waiting or assigned remain available to staff without starting an AI job.

Jobs survive service restarts. A job may invoke the model more than once, but at most one AI reply is stored per triggering message. Repeating a POST creates a separate customer message. Queue internals and provider errors are not exposed to clients.

### Ticket synchronization

Both `/api/customer/tickets` and `/api/support/tickets` accept the following authenticated GET suffixes using the same keys and account scope as their lists.

- `/events` returns an SSE stream. Send the last processed numeric cursor in `Last-Event-ID` to replay missed `ticket` frames. Each has an ID and a JSON object containing only `ticket_id`. On `ready`, synchronize the current list and selected thread. Heartbeats are comments. Reconnect with the latest cursor after interruption.
- `/{id}/messages` returns ticket details with a message window in chronological order and `has_more` in the requested direction. Use `limit` (default 30, maximum 100) and optionally either `before_id` (older) or `after_id` (newer). Without a cursor this returns the latest window. Existing full-detail GETs remain available.

### Customer preferences and ratings

Use the customer credential (`X-Customer-Key`) for these endpoints.

- `GET /api/customer/preferences` reads the active style. `POST /api/customer/preferences` accepts `{"style":"brief"}` or `{"style":"detailed"}`; send `{"style":null}` to clear. The opt-in preference expires after 30 days (`expires_at`, Unix time). Free-form text is not accepted.
- `POST /api/customer/tickets/{id}/rating` accepts `{"score":5}` (integer 1–5). One editable rating per closed ticket. An open ticket returns 409; a ticket outside the customer scope returns 404.

### Staff operations

`GET /api/operations?account_id=100000&days=7` requires staff access to the account. The window uses Shanghai calendar days (1–30, default 7). Ticket and rating statistics use tickets created in that window; the current waiting backlog is not restricted to it. The dashboard includes recent runs (up to 30), success rate, P95 latency and usage.

Set `MODEL_PRICING_JSON` by provider/model, e.g. `{"deepseek/demo":{"input":2,"output":6}}` (illustrative CNY per million tokens, not a quoted rate). Estimated cost requires usage and prices for every model round. Missing cost is not zero.

The account-scoped `reply_queue` includes `active`, `oldest_ready_seconds` (null when none is due), and rolling `failed_last_hour`, plus alert codes and thresholds. It has no ticket ID, customer ID, message content, or provider exception details. The selected dashboard date range does not change these current queue signals.

### Save FAQ

```http
POST /api/faqs
```

Request:

```json
{
  "question": "How do I install it?",
  "answer": "Follow the installation guide.",
  "score": 5,
  "account_id": "100000"
}
```

Response:

```json
{
  "message": "success",
  "candidate": {
    "id": 42,
    "account_id": "100000",
    "question": "How do I install it?",
    "answer": "Follow the installation guide.",
    "score": 5,
    "status": "pending_review"
  }
}
```

The API redacts common identifiers and saves a candidate for human review. When
`conversation_id` is supplied, it uses the last completed exchange from that
account's stored conversation.

### Review FAQ

Use `GET /api/faq-candidates?account_id=100000` to list candidates and check the
caller's `can_review` flag. Review a candidate with
`POST /api/faq-candidates/{candidate_id}/review` and an account-scoped staff
key with `can_review_faq`.

```json
{
  "account_id": "100000",
  "action": "publish",
  "question": "How do I install it?",
  "answer": "Follow the installation guide."
}
```

For rejection, send `action: "reject"` with the account ID. The response is
the updated candidate. Publication writes the reviewed FAQ to MySQL in the
same transaction as the decision. With Dify enabled, retrieval combines
matching reviewed FAQs with Dify results. Existing Dify documents keep
their ownership metadata. Existing published FAQ entries retain their current
retrieval status. The review queue applies to new submissions.

### Quality Check

```http
POST /api/quality-check
```

Request:

```json
{
  "content": "Customer service reply to inspect",
  "keywords": "absolute, guarantee",
  "model": "customer-service-agent"
}
```

Response:

```json
{
  "result": "Quality inspection result",
  "structured_result": {
    "risk_level": "high",
    "risk_score": 93,
    "hit_count": 2,
    "hits": [
      {
        "rule_id": "absolute_language",
        "category": "Absolute wording",
        "severity": "high",
        "keyword": "absolute",
        "start": 18,
        "end": 26,
        "evidence": "absolute",
        "description": "Risk description",
        "suggestion": "Rewrite the reply with verifiable wording."
      }
    ],
    "suggestions": ["Rewrite the reply with verifiable wording."]
  },
  "metadata": {},
  "bot_usage": {}
}
```

`structured_result` is generated by local deterministic rules and is returned
even when mock mode or a remote model is used. It is intended for frontend
highlighting, dashboards, and automated quality gates.

### Summary

```http
POST /api/summary
```

Request:

```json
{
  "messages": [
    {
      "role": "user",
      "content": "I want to return this order."
    },
    {
      "role": "assistant",
      "content": "Please provide the order number."
    }
  ],
  "model": "customer-service-agent"
}
```

Response:

```json
{
  "summary": "Conversation summary",
  "metadata": {},
  "bot_usage": {}
}
```

## Products

```http
GET /api/v3/bots/chat/completions/products
```

Response:

```json
{
  "products": [
    {
      "name": "车载收纳盒",
      "description": "车载收纳盒是一款为汽车提供收纳功能的产品。",
      "cover_image": "tos://..."
    }
  ],
  "total": 10
}
```

## Conversations

The backend now stores chat turns in MySQL.

Set `DATABASE_URL` to your project-only MySQL account:

```env
DATABASE_URL=mysql+pymysql://customer_service_agent:change_me@127.0.0.1:3306/customer_service
```

Additional persistence endpoints:

- `GET /api/conversations/{conversation_id}/tool-calls?account_id=...`
- `GET /api/quality-reviews?account_id=...`
- `GET /api/faq-candidates?account_id=...`

`account_id` is required on all of these endpoints and on the two below. A
missing or empty value returns 422, so a request can never list data across
accounts.

List recent conversations:

```http
GET /api/conversations?account_id=100000&limit=50
```

Get one conversation:

```http
GET /api/conversations/{conversation_id}?account_id=100000
```

Chat responses include:

```json
{
  "metadata": {
    "conversation_id": "conv_xxx"
  }
}
```

Pass the same ID in the next chat request to continue the same stored
conversation:

```json
{
  "metadata": {
    "account_id": "100000",
    "conversation_id": "conv_xxx"
  }
}
```

## Chat Completion

```http
POST /api/v3/bots/chat/completions
```

Request:

```json
{
  "stream": false,
  "model": "customer-service-agent",
  "metadata": {
    "account_id": "100000",
    "support_functions": [
      "product_description",
      "product_recommend",
      "order_check",
      "package_track",
      "order_refund"
    ],
    "product_list": ["车载收纳盒", "车载手机超级快充"]
  },
  "messages": [
    {
      "role": "user",
      "content": "帮我查一下这个账号之前买过哪些商品。"
    }
  ]
}
```

Response follows the OpenAI-compatible chat completion shape:

```json
{
  "id": "mock-...",
  "object": "chat.completion",
  "model": "mock-customer-service-agent",
  "choices": [
    {
      "index": 0,
      "finish_reason": "stop",
      "message": {
        "role": "assistant",
        "content": "亲，已查到账号 100000 下共有 3 笔订单。右侧可以查看订单状态和商品信息。"
      }
    }
  ],
  "bot_usage": {
    "action_details": [
      {
        "name": "mock_support",
        "tool_details": [
          {
            "name": "order_check",
            "input": {"account_id": "100000"},
            "output": []
          }
        ]
      }
    ]
  }
}
```

## Conversation Summary

```http
POST /api/v3/bots/chat/completions/summary
```

Request body uses the same `stream`, `model`, and `messages` fields as chat
completion.

## Quality Inspection

```http
POST /api/v3/bots/chat/completions/quality_inspection
```

Example message:

```json
{
  "stream": false,
  "model": "customer-service-agent",
  "messages": [
    {
      "role": "user",
      "content": "user: 这个还能便宜吗？\nassistant: 这款已经是全网最低价。"
    }
  ]
}
```

## Next Questions

```http
POST /api/v3/bots/chat/completions/next_question
```

Returns three suggested follow-up questions separated by line breaks.

## Save FAQ

```http
POST /api/v3/bots/chat/completions/save_faq
```

Request:

```json
{
  "question": "安装方法",
  "answer": "可参考商品详情页视频说明进行安装。",
  "score": 5,
  "account_id": "100000"
}
```

This endpoint submits a candidate to the same review queue as `POST /api/faqs`.
## After-sales work

An assigned employee can call `POST /api/support/tickets/{ticket_id}/refund` with `{"reason":"..."}` for the ticket's verified order. The server creates and links the local refund atomically, or returns the already linked refund on a repeat request.

`GET /api/support/after-sales` accepts `status=active|history`, `offset` and `limit`. It returns `refunds`, `faq_candidates`, `can_approve_refunds`, `can_review_faq` and `refund_supported`. The queue uses the current staff account scopes and roles. Active refunds include requests pending approval, approved requests awaiting execution and failed requests awaiting review. The history includes terminal decisions and reviewed failures.

Use the existing refund approval, rejection and execution endpoints for the actions. For a failed refund, `POST /api/support/after-sales/refunds/{refund_id}/review-failure` with `{"note":"..."}` records the supervisor and review time. Repeating the same review is safe. Reviewing a failure preserves its status.

Staff ticket detail includes `refund_supported` and `refund`. Customer ticket detail exposes the refund ID, order ID, status, update time and review time. The workbench uses the canonical local refund record. Execution marks the order as refunded in the local database.

For a pending FAQ deep link, `GET /api/faq-candidates?account_id=...&candidate_id=...` returns only the selected record if it belongs to the requested account.
