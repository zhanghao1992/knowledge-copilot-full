# features/ —— 后续周次功能落点

当前前端覆盖到**第 10 周**（`llm-chat/`、`rag/`、`tools/`、`graph/`、`stream/` 已落地）。
后端每周长出新能力时，在这个目录按功能建模块，保持 `api/`（纯 HTTP 契约）
与 `features/`（页面 + 交互状态机）分层，与后端 `routes/` vs `services/` 的分层呼应。

## 已落地

### W5 `llm-chat/`（首个 LLM API，非流式）

- `ChatPage.jsx` → POST `/chat`：单轮问答，展示 answer、model、finish_reason、
  真实 usage 与 tiktoken 估算对照；temperature 0/0.3/1 三档。
- `ConversationsPage.jsx` → `/conversations`：左侧会话列表（属主隔离，他人会话 404），
  右侧消息气泡流；POST 后用后端返回的 user/assistant 两条落库消息一次性追加，
  发送失败把草稿还回输入框。教学验证：「我叫张三」→「我叫什么」同会话能答对。
- `TagsPage.jsx` → POST `/chat/tags`：结构化输出（摘要 ≤30 字 / 标签 ≤5 / 四分类），
  前端直接消费 Pydantic 校验后的响应对象。
- 本周刻意不做流式：SSE 打字机是 W10 的重头戏（手写 fetch + ReadableStream）。

### W6/W7 `rag/`（混合检索 RAG）

- `RagPage.jsx` → POST `/rag/ask`：问题 → 向量+BM25 两路召回 → RRF 融合 →
  （可选）cross-encoder 重排 → 父块整节喂 LLM；答案下行内 `[n]` 与 sources 对齐。
- sources 卡片显示 section、向量距离 / BM25 分 / RRF 分（任一分都可能为 null，必须判空）；
  `hit_count=0` 显示「资料不足」badge。
- 纯编号/型号问题由 BM25 一路兜底；多轮追问的 query 改写在后端完成（W7，需传 history，页面 W10 随多轮一起接）。

### W9 `graph/`（LangGraph 状态图 + 人工审批）

- `GraphPage.jsx` → POST `/graph/chat`：节点执行时间线（retrieve / agent / tools / confirm）、
  `status=done|interrupted`、thread_id 展示与续接。
- 审批卡片消费 `interrupt.{title,action}`，批准/拒绝走 POST `/graph/resume`；
  「查看 checkpoint 快照」走 GET `/graph/state/{thread_id}`，显示 `next` / 消息数 / 待审动作。
- `src/api/graph.js` 对 thread_id 做 `encodeURIComponent`：key 里含 `u1:` 冒号，
  后端会自动解码；幂等前缀由服务端保证（重复拼接会找不到断点）。
- 本周仍非流式：steps 一次性返回，W10 已在 `stream/` 按节点逐帧推 SSE。

### W10 `stream/`（SSE 全栈联调）

- `StreamPage.jsx` → POST `/graph/chat/stream`：逐字打字机、消息状态机
  （`idle/streaming/done/error/aborted/waiting`）、停止生成、工具过程时间线、
  interrupt 确认卡片、引用角标、失败重试、事件流诊断面板。
- `src/api/sseProtocol.js` 纯解析（按 `\n\n` 分帧、保留半包），`sse.js` 负责
  `fetch + ReadableStream` IO，`stream.js` 是业务接口层；分层对应后端
  `sse.py`（帧格式）/ `routes/stream.py`（HTTP）。
- 安全渲染：模型输出统一走 `components/Markdown.jsx`（react-markdown v10），
  Markdown 里夹带的原生 HTML 只会原样显示成文本；不用
  `dangerouslySetInnerHTML` / `rehype-raw`（课程坑 7）。用户消息仍纯文本渲染。
- `scripts/check-sse-protocol.mjs`（`npm run check:sse`）把 11 种切块大小的
  半包回归固化下来，改分帧逻辑一键复验。

### W10 后半轮 `pages/documents/`（异步上传，复用原页面不另建 feature）

- `DocumentsPage.jsx` → `POST /documents/upload`（202）/ `GET /documents/{id}/status`
  / `POST /documents/{id}/reindex`：点击或拖拽多选、上传百分比、三态 badge +
  `index_progress` 进度条、失败原因与「重建索引」。
- `src/api/documents.js` 的 `uploadDocument()` 用 XHR 拿上传进度，
  `getDocumentStatus()` / `reindexDocument()` 走统一 fetch；`ACCEPTED_SUFFIXES` 与
  `MAX_UPLOAD_BYTES` 常量在前端先拦一道，后端仍做权威校验（413 / 415）。
- 轮询：把列表里所有 `processing` 行合并成**一个** interval，`terminal` 收敛后停，
  卸载清 timer；上传中的 XHR 由 `AbortController` 取消。
- `styles/app.css` 追加 `.doc-dropzone` / `.doc-progress*` 一组样式，沿用设计令牌，
  未引入任何 UI 库。

## 预定结构（随课程推进逐周创建）

| 周次 | 目录 | 对应后端 | 前端要点（见 学习文档/week10-streaming-react.md） |
|---|---|---|---|
| ~~W5~~ ✅ | ~~`features/llm-chat/`~~ | ~~首个 LLM 调用路由（OpenAI 兼容）~~ | 已完成：单轮 / 多轮 / 结构化输出三个页面（见上） |
| W6/W7 ✅ | `features/rag/` | embedding + 向量库 + 混合检索 | 已完成：RAG 问答 + sources；文件上传/状态轮询已在 W10 后半轮落地 |
| W8 ✅ | `features/tools/` | function calling | 已完成：工具 Agent 问答 + steps 过程卡片 + history 滑窗演示 |
| W9 ✅ | `features/graph/` | LangGraph 状态图 + checkpoint | 已完成：节点时间线 / interrupt 审批 / 快照（见上） |
| W10 ✅ | `features/stream/` | `/graph/chat/stream` SSE | 已落地：打字机 / 停止 / 时间线 / 审批卡片（见上） |
| W11 | `features/observability/` | metrics/eval | token 用量、trace 展示 |
| W12 | 部署 | — | 环境变量、产物、httpOnly cookie 升级评估 |

## W10 SSE 的落点（已落地，课程规定手写实现）

- `src/api/sseProtocol.js` + `sse.js`：**手写 `fetch + ReadableStream`** 解析 SSE 分帧
  （`event:` / `data:` + 空行分隔，保留残包处理半包粘包），不用 `EventSource`
  （它只支持 GET、不能带 Authorization 头），也不引第三方库。
- 事件协议严格对齐后端 `app/services/sse.py`：`meta / token / sources / tool / interrupt / error / done`。
- 消息状态机：`idle / streaming / done / error / aborted / waiting`；
  `AbortController` 中断，中断信号同时让后端取消上游 LLM 调用（`request.is_disconnected()`）。
- 模型输出默认**不执行原始 HTML**（防 XSS）：富文本统一走
  `components/Markdown.jsx`（react-markdown v10，W10 选做已补齐），
  它把夹生 HTML 转成纯文本节点、默认剥离 `javascript:` 链接；不挂 rehype-raw。
  `npm run check:markdown` 把这些安全断言固化为回归。
- 危险操作确认卡片在 W9 的 `features/graph/` 落地，W10 已改成 `event: interrupt`
  帧驱动、复用原 thread_id 的 `/graph/resume/stream` 同对话恢复。
- 后半轮已落地（在 `src/pages/documents/`，不另建 feature）：拖拽上传 + XHR 上传进度、
  `processing/ready/failed` 三态轮询、失败重建索引；后端 BackgroundTasks 真异步索引。
  还没做：多会话草稿保留、长对话上翻不强制吸底。

## 同步步骤速查（每周做后端时）

1. 后端改了 `app/schemas.py` → 先改 `docs/api-mapping.md`（字段一一对照，无 TS 镜像）。
2. 后端新增路由 → `src/api/` 加同名 `.js` 模块；路径前缀永远是 `/api/v1`。
3. 页面/交互写进本目录；路由注册到 `src/App.jsx`，导航加到
   `src/components/AppLayout.jsx` 的 `NAV_ITEMS`。
4. 总览页 `src/pages/DashboardPage.jsx` 的 `API_INVENTORY` 勾选覆盖状态。
5. `npm run build` 必过；再开前后端做一次浏览器冒烟。
