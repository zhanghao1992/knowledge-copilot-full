# 前后端契约映射表（同步升级的唯一事实对照）

> 后端：`knowledge-copilot/app/`（FastAPI，统一前缀 `/api/v1`）
> 前端：`knowledge-copilot-web/src/`
> 当两边看起来不一致时，**以后端代码 + 后端 `/docs` Swagger 为准**，改前端对齐。
> 后端做破坏性改动时，必须同时更新本表。

## 1. 横切约定

| 主题 | 后端实现 | 前端实现 |
|---|---|---|
| API 前缀 | `main.py: API_PREFIX = "/api/v1"` | `client.js: BASE_URL`（env `VITE_API_BASE_URL`，默认 `/api/v1`，dev 走 Vite 代理） |
| 业务错误体 | `core/errors.py: AppError` → `main.py` 处理器 → `{"error":{"code","message"}}` | `client.js: buildError` 解析为 `ApiError(status, code, message)` |
| 参数校验错误 | FastAPI/Pydantic 自动 422 `{"detail":[{"loc","msg","type"}]}` | 拍平为 `ApiError.fieldErrors = {字段: msg}` 显示在表单对应字段下 |
| 网络失败 | — | fetch reject → `ApiError(0, "network_error", "无法连接服务器…")` |
| 认证方案 | `deps.py: HTTPBearer(auto_error=False)` | `client.js` 自动加 `Authorization: Bearer <token>` |
| token 生命周期 | JWT，默认 30 分钟（`APP_ACCESS_TOKEN_EXPIRE_MINUTES`） | 存 localStorage；刷新页面用 `/auth/me` 验证；过期收到 401 自动登出 |
| 权限 | `require_role("admin")` → 403 `forbidden` | `RequireAuth` / `RequireAdmin` 守卫 + 导航项按 role 隐藏（仅 UX） |
| 分页信封 | `schemas.py: Page[T] {items,total,skip,limit}` | 前端按 `{items,total,skip,limit}` 读取（无 TS 镜像）；`Pagination.jsx` |
| CORS | `config.py: cors_origins` 默认放行 5174 端口 | dev 同源代理（5174→8001），不依赖 CORS；生产在后端精确配置前端域名 |
| request id | `deps.py: get_request_id`（读 `X-Request-Id` 头，缺省 uuid） | 接口演练页可直观看到；后续周次在错误日志里透传 |

## 2. 接口逐个对照

### health（W1）
`app/api/routes/health.py` ↔ `src/api/health.js`

| 方法 | 路径 | 请求 | 响应 | 备注 |
|---|---|---|---|---|
| GET | `/health` | — | `{status, environment, request_id}` | W12 扩展为 DB/Redis/LLM 依赖探针，届时前端按返回读取新字段 |

### echo / hello（W1）
`app/api/routes/echo.py` ↔ `src/api/echo.js`

| 方法 | 路径 | 请求体 | 响应 | 失败 |
|---|---|---|---|---|
| POST | `/echo` | `{message: string(1..1000), times: int(1..10)}` | `{reply, request_id}` | 422 |
| GET | `/hello` | — | `{say, request_id}` | — |

### auth（W4）
`app/api/routes/auth.py` ↔ `src/api/auth.js` ↔ `src/auth/AuthContext.jsx`

| 方法 | 路径 | 请求体 | 成功响应 | 失败 |
|---|---|---|---|---|
| POST | `/auth/register` | `{email: EmailStr, password: 8..128, name: 1..100}` | 201 `UserOut`（**不签发 token**） | 409 `email_registered`；422 |
| POST | `/auth/login` | `{email, password}` | 200 `{access_token, token_type:"bearer", expires_in}` | 401 `invalid_credentials`（邮箱不存在与密码错**同文案**）；422 |
| GET | `/auth/me` | Bearer | `UserOut` | 401 `not_authenticated` / `user_not_found` |

`UserOut = {id:number, email:string, name:string, role:string}`，role 取值 `user` | `admin`（默认 `user`）。

前端特殊处理：登录接口 401 使用 `skipAuthRedirect`，只在表单提示、不触发全局登出。

### documents（W4）
`app/api/routes/documents.py` ↔ `src/api/documents.js` ↔ `src/pages/documents/`

| 方法 | 路径 | 请求 | 响应 | 失败 |
|---|---|---|---|---|
| GET | `/documents?skip=&limit=` | Bearer | 200 `Page[DocumentOut]`，limit 默认 20、上限 100 | 401 |
| POST | `/documents` | `{title:1..200, content?:""≤50000}` | 201 `DocumentOut`（同步索引，W4 契约保留） | 401 / 422 |
| POST | `/documents/upload` | multipart `file` + 可选 `title` | **202** `DocumentAcceptedOut` → 轮询 `/status` | 401 / 413 / 415 / 422 |
| GET | `/documents/{id}/status` | Bearer | 200 `DocumentStatusOut`（无正文，轮询用） | 401 / **404** |
| POST | `/documents/{id}/reindex` | Bearer | **202** `DocumentAcceptedOut` | 401 / **404** / 400 `document_empty` |
| GET | `/documents/{id}` | Bearer | 200 `DocumentOut` | **404 `document_not_found`（不存在与越权同响应）** |
| PATCH | `/documents/{id}` | `{title?:string, content?:string}`，缺省/null 不改 | 200 `DocumentOut` | 401 / 404 / 422 |
| DELETE | `/documents/{id}` | Bearer | 204 空体 | 401 / 404 |

```
DocumentOut        = {id, title, content, owner_id, status,
                      index_progress, chunk_count, index_error, source_filename}
DocumentAcceptedOut= {id, title, status:"processing", index_progress:0,
                      poll_url, message}
DocumentStatusOut  = {id, status, index_progress, chunk_count,
                      index_error, source_filename, terminal, poll_after_ms}
```

W10 后半轮字段都为「只增不减」：`index_progress` / `chunk_count` 有默认值，
旧调用方与手工构造的 ORM 对象照样能序列化。三条新接口详细契约见第 8 节。
铁律：请求体不出现 `owner_id`；owner 以后端 JWT 解出的 `current_user.id` 为准；
`status` 由服务端状态机写入，前端**只读**，传了也会被忽略。

### admin（W4）
`app/api/routes/admin.py` ↔ `src/api/admin.js` ↔ `src/pages/admin/AdminUsersPage.jsx`

| 方法 | 路径 | 响应 | 失败 |
|---|---|---|---|
| GET | `/admin/users` | 200 `Array<{id,email,name,role,document_count}>` | 401 / 403 `forbidden` |

### chat（W5）
`app/api/routes/chat.py` ↔ `src/api/chat.js` ↔ `src/features/llm-chat/`

全部 Bearer 鉴权。本周消费**非流式**接口；`/chat/stream` 与 `/conversations/{id}/stream`
（SSE）按课程在 W10 用手写 `sse.js` 接入。

| 方法 | 路径 | 请求体 | 成功响应 | 失败 |
|---|---|---|---|---|
| POST | `/chat` | `{message:1..8000, temperature?:0..2\|null}` | 200 `ChatOut` | 401 / 422 / LLM 错误（见下） |
| POST | `/chat/tags` | `{content:1..20000}` | 200 `DocumentTags` | 422 `llm_invalid_output`（重试后仍不合 schema）/ LLM 错误 |
| POST | `/conversations` | `{title?:""≤200}` 可空 | 201 `ConversationOut` | 401 / 422 |
| GET | `/conversations?skip=&limit=` | Bearer | 200 `Page[ConversationOut]`，默认按 id 倒序 | 401 |
| GET | `/conversations/{id}/messages` | Bearer | 200 `MessageOut[]` | **404 `conversation_not_found`（不存在与越权同响应）** |
| POST | `/conversations/{id}/messages` | `{message:1..8000, temperature?}` | 200 `ConversationReplyOut` | 401 / 404 / 422 / LLM 错误 |

- `ChatOut = {answer, model, finish_reason, prompt_tokens, completion_tokens, estimated_prompt_tokens}`。
  `finish_reason`：`stop` 正常 / `length` 被 max_tokens 截断（UI 给 warning badge）。
  真实 tokens 来自 API usage（计费依据），estimated 是 tiktoken 本地估算，仅对照用。
- `ConversationOut = {id, title, user_id}`；
  `MessageOut = {id, conversation_id, role:"user"|"assistant", content, prompt_tokens, completion_tokens}`
  （user 消息的两个 token 字段为 `null`）。
- `ConversationReplyOut = {user_message, assistant_message, model, finish_reason}`，前端一次追加两条气泡。
- `DocumentTags = {summary:≤30字, tags:string[≤5], category:"技术"|"产品"|"商务"|"其他"}`：
  后端用同一份 Pydantic 模型同时约束 LLM 出参与 HTTP 响应，前端拿到即类型安全。
- LLM 错误仍走统一信封（不是裸 500）：401 key 错、429 限流、超时/5xx（后端内部重试后仍失败）、
  `llm_invalid_output` 结构化失败；前端用 `ApiError.message` 原样展示即可。
  流式开始后出错则只能进 SSE `event: error`（W10 处理）。

### rag（W7）
`app/api/routes/rag.py` ↔ `src/api/rag.js` ↔ `src/features/rag/RagPage.jsx`

| 方法 | 路径 | 请求体 | 成功响应 | 失败 |
|---|---|---|---|---|
| POST | `/rag/ask` | `{question:1..2000, history?:[{role,content}]}` | 200 `RagAnswerOut` | 401 / 422 / LLM 错误 |

- `RagAnswerOut = {answer, hit_count, sources:[{index,doc_id,title,chunk_idx,section,section_path,char_start,snippet,distance,keyword_score,rrf_score}]}`。
- `sources[].index` 与 answer 里的行内引用 `[n]` 对齐；两路检索皆空时 `hit_count=0`、
  `sources=[]`，answer 固定为「根据现有资料无法回答」（后端短路，不调 LLM）。
- 属主隔离在向量/BM25 两路各自强制，跨用户文档搜不到。

## 3. 数据模型对照（ORM ↔ 前端对象）

`app/models.py`：

| 表 | 列 | 前端何时需要 |
|---|---|---|
| `users` | id, email(uniq), name, hashed_password（永不暴露）, role, created_at | 注册/资料只接触 UserOut，响应里永远不会有密码字段 |
| `documents` | id, title, content, owner_id(FK users, ON DELETE CASCADE), created_at | 当前 DocumentOut 未返回 created_at；后端若补到 schema，前端同步加可选字段 |
| `conversations` | id, title, user_id(FK users, ON DELETE CASCADE), created_at | `ConversationOut` 暴露 id/title/user_id；属主隔离同 documents |
| `messages` | id, conversation_id(FK, ON DELETE CASCADE), role, content, prompt_tokens, completion_tokens, created_at | user 消息 tokens 为 null；assistant 落真实 usage，为 W11 成本看板攒数据 |

## 4. 周次演进时的改法（预告）

- **W5 LLM**（已完成）：`src/api/chat.js` + `src/features/llm-chat/` 三个页面；
  非流式先行，错误走统一错误体（W5 另有两个老格式 SSE 端点，见第 1 节）。
- **W10 后半轮上传（已落地）**：`src/api/documents.js` 的 `uploadDocument()` 用
  `XMLHttpRequest` 而非统一 `fetch`——fetch 至今没有**上传**进度事件（只有响应体
  `ReadableStream`），百分比只能靠 `xhr.upload.onprogress`。这是唯一绕开
  `http.request` 的接口，所以 token / 401 / 错误信封都显式复用 `client.js` 的
  同一套辅助函数，认证与错误处理不出现两套事实来源；FormData 不设 Content-Type，
  让浏览器自动补 boundary。状态 badge 按 `processing`(warning) / `ready`(success)
  / `failed`(danger) 语义实现，详见第 8 节。
- **W10 SSE**（已落地）：`src/api/sseProtocol.js`（纯分帧）+ `sse.js`（手写
  `fetch + ReadableStream`）+ `stream.js`，事件契约
  `meta/token/sources/tool/interrupt/error/done` 见第 7 节。
  `npm run check:sse` 固化半包回归；`src/features/stream/` 是联调页。

## 5. W8 工具 Agent 契约（`src/api/tools.js`）

| 方法 | 路径 | 请求体 | 成功响应 | 失败 |
|---|---|---|---|---|
| POST | `/agent/chat` | `{message:1..4000, history?:[{role,content}]≤20, max_iterations?:1..10}` | 200 `AgentChatOut` | 401 / 422 / LLM 错误 |

- `AgentChatOut = {answer, steps:[{iteration,name,arguments,result,ok}], iterations,
  prompt_tokens, completion_tokens, model, truncated}`。
- `steps[].arguments` 是模型给出的**原始 JSON 字符串**（可能是坏 JSON / 错类型，故意不解析，
  便于观察故障注入）；`steps[].result` 是回灌给模型的结果，失败时形如
  `{"error":"invalid_args|invalid_json|unknown_tool|tool_failed","detail":...}`，
  此时 `ok=false`，但 HTTP 仍是 200——工具失败不该变成用户可见的 500。
- `truncated=true` 表示达到 `max_iterations` 被熔断，`answer` 是兜底话术。
- 前端**不传** `user_id` / `role`：属主身份只由服务端从 JWT 注入；模型参数里塞的
  身份字段会被 Pydantic 静默丢弃。`history` 只收 `user`/`assistant`，system 由服务端注入。
- 工具白名单：`calculator` / `get_weather`（模拟数据）/ `list_my_documents` /
  `get_document` / `search_knowledge_base`。本页面 steps 一次性返回（非流式），
  W10 的 `/stream` 已改成 SSE 逐帧推送（见第 7 节）。

## 6. W9 图编排契约（`src/api/graph.js`）

| 方法 | 路径 | 请求 | 成功响应 | 失败 |
|---|---|---|---|---|
| POST | `/graph/chat` | `{message:1..4000, thread_id?:string≤80, prefetch?:bool, max_rounds?:1..10}` | 200 `GraphChatOut` | 401 / 422 |
| POST | `/graph/resume` | `{thread_id:1..80, decision:"approved"\|"denied"}` | 200 `GraphChatOut` | 400 `no_pending_interrupt` / 401 / 422 |
| GET | `/graph/state/{thread_id}` | Bearer + 路径参数 | 200 `GraphStateOut` | 401 |

- `GraphChatOut = {thread_id, status:"done"|"interrupted", answer,
  steps:[{iteration,node,detail}], interrupt:{type,title,action}|null,
  iterations, error:string|null}`；`GraphStateOut = {thread_id, next:string[],
  iterations, messages, pending_action}`。
- `thread_id` 是 checkpoint 主键，服务端加 `u{用户id}:` 前缀做属主隔离且**幂等**：
  chat 返回的完整 key 可以原样带回 resume / state（GET 时前端 `encodeURIComponent`）。
  两个用户都传同一个 `thread_id` 也落在不同命名空间，读不到对方的状态。
- `steps[].node` ∈ `retrieve / agent / tools / confirm`，与状态图节点一一对应；
  `detail` 是人类可读的过程描述（含熔断 / 降级 / 错误文案），不是结构化数据。
- `status="interrupted"` 表示图在 `confirm` 节点被 `interrupt` 暂停，删除**尚未执行**；
  只有 `resume(decision="approved")` 之后服务端才按 JWT 身份执行删除。
- `error` 非空（如 `recursion_limit` / 模型异常）时 HTTP 仍是 200，属「可解释的降级」，
  不是 500；前端按普通结果展示。前端不传 `user_id` / `role`。

## 7. W10 SSE 流式契约（`src/api/sse.js` + `sseProtocol.js` + `stream.js`）

| 方法 | 路径 | 请求 | 成功响应 | 失败 |
|---|---|---|---|---|
| POST | `/graph/chat/stream` | 同 `/graph/chat` | 200 `text/event-stream` | 401 / 422（响应头之前） |
| POST | `/graph/resume/stream` | 同 `/graph/resume` | 200 `text/event-stream` | 400 `no_pending_interrupt` / 401 / 422 |

帧格式：每帧 `event: <name>\ndata: <单行 JSON>\n\n`，中文不转义，恒单行 data。
响应头带 `Cache-Control: no-cache` / `Connection: keep-alive` / `X-Accel-Buffering: no`。

| 事件 | data | 前端处理 |
|---|---|---|
| `meta` | `{thread_id, model, resumed}` | **先存 thread_id**，后面 interrupt 卡片靠它 resume |
| `token` | `{delta}` | 函数式 setState 追加，避免闭包旧值丢字 |
| `sources` | `{sources:[{index,doc_title,section,snippet}]}` | 引用角标 |
| `tool` | `{node,status,iteration,tool?,detail?}` | 时间线；按 `(node,iteration,status,tool)` 去重 |
| `interrupt` | `{type,title,action,thread_id}` | 弹确认卡片，状态标 waiting |
| `error` | `{code,message}` | 状态标 error + 重试按钮（HTTP 仍是 200） |
| `done` | `{finish_reason,usage,iterations,steps}` | `stop/interrupted/error` 决定最终状态 |

- **流式开始后不能改状态码**：200 头已发出，所有上游异常只能走 `event: error`。
  发生在响应头之前的 401 / 422 / `no_pending_interrupt` 仍走标准错误信封。
- 半包/粘包：前端按 `\n\n` 切分、保留残片到 buffer，`TextDecoder` 用
  `{stream:true}` 防汉字被拆成乱码；`npm run check:sse` 固化 13 组回归。
- 去重原因：LangGraph 从 checkpoint 恢复时会**重放已跑过的节点**，
  `confirm` 的 `running` 事件在 resume 时会再来一次，不去重时间线会重复显示。
- 安全：模型输出不可信，一律 `{text}` 文本节点渲染，不用 `dangerouslySetInnerHTML`
  / `rehype-raw`；`thread_id` 仍由服务端加 `u{用户id}:` 前缀隔离。

## 8. W10 后半轮：异步上传与索引状态机（`src/api/documents.js` + `pages/documents/`）

| 方法 | 路径 | 请求 | 成功响应 | 失败 |
|---|---|---|---|---|
| POST | `/documents/upload` | `multipart/form-data`：`file`（必填，.md/.markdown/.txt/.pdf/.docx，≤10 MB）+ `title`（可选 ≤200） | **202** `DocumentAcceptedOut` | 401 / 413 `file_too_large` / 415 不支持的扩展名 / 422 |
| GET | `/documents/{id}/status` | Bearer | 200 `DocumentStatusOut` | 401 / **404 `document_not_found`**（越权与不存在同响应） |
| POST | `/documents/{id}/reindex` | Bearer | **202** `DocumentAcceptedOut` | 401 / **404** / 400 `document_empty`（正文为空，重试无意义） |

**为什么是 202 而不是 201**：只创建了一行 `status=processing` 的占位记录，
切块 / embedding 还没做。202 响应里的 `poll_url` 让前端不必自己拼地址，拿到就开始轮询。

状态机（服务端写，前端只读）：

```
processing(0 已接收 → 10 重新排队 / 20 解析完成 → 50 切块+embedding)
    → ready(100, chunk_count>0)
    └─ 任意一步抛错 → failed(index_error=原因, 前端可点「重建索引」)
```

每一步进度都在**独立短事务里提交**——未提交的改动对另一条轮询连接不可见，
前端会一直看到旧值。解析（pymupdf / python-docx）和 embedding 都走
`asyncio.to_thread` / `aembed_texts`，不堵事件循环。

**实测踩到的坑**：FastAPI 0.143 里 `get_db` 这个 yield 依赖要等 BackgroundTasks
跑完才退出，请求级写事务会一直占着；后台任务用另一条连接 UPDATE 同一行必然
`database is locked`。所以上传 / 重排两条路由完全不用请求级 session，改用
`session_factory` 开短事务、显式提交后再排任务；后台只拿 `doc_id` / `owner_id` /
文件字节这些不可变值（传 ORM 对象会 `DetachedInstanceError`）。

前端轮询约定：

- 列表里所有 `status === "processing"` 的行合并成一次定时轮询，**不是一行一个 interval**。
- `terminal === true` 时停轮询；`processing` 时按服务端建议的 `poll_after_ms`（1200 ms）续问。
- 组件卸载 / 页面切走必须清掉 timer；上传中的 XHR 用 `AbortController` 取消。
- 上传进度（0–100%）来自 `xhr.upload.onprogress`，与后台索引进度是两个概念，
  列表里展示的是后者的 `index_progress`。

同批修掉的 W5 遗留债：`POST /conversations/{id}/stream` 在流失败 / 断连时
由生成器 `finally` 删除本轮悬挂的 user 消息，不留半截对话；正常结束时消费
`include_usage` 的真实 usage 落库（拿不到才回退 tiktoken 估算）。
`stream_chat` 新增可选 `usage_sink: dict[str,int]`（调用方传入的可变字典，
流式客户端把末尾 usage chunk 写进去），W5 的非流式路径零改动。
