# features/ —— 后续周次功能落点

当前前端覆盖到**第 5 周**（`llm-chat/` 已落地）。
后端每周长出新能力时，在这个目录按功能建模块，保持 `api/`（纯 HTTP 契约）
与 `features/`（页面 + 交互状态机）分层，与后端 `routes/` vs `services/` 的分层呼应。

## 已落地

### W5 `llm-chat/`（首个 LLM API，非流式）

- `ChatPage.tsx` → POST `/chat`：单轮问答，展示 answer、model、finish_reason、
  真实 usage 与 tiktoken 估算对照；temperature 0/0.3/1 三档。
- `ConversationsPage.tsx` → `/conversations`：左侧会话列表（属主隔离，他人会话 404），
  右侧消息气泡流；POST 后用后端返回的 user/assistant 两条落库消息一次性追加，
  发送失败把草稿还回输入框。教学验证：「我叫张三」→「我叫什么」同会话能答对。
- `TagsPage.tsx` → POST `/chat/tags`：结构化输出（摘要 ≤30 字 / 标签 ≤5 / 四分类），
  前端直接消费 Pydantic 校验后的类型安全对象。
- 本周刻意不做流式：SSE 打字机是 W10 的重头戏（手写 fetch + ReadableStream）。

## 预定结构（随课程推进逐周创建）

| 周次 | 目录 | 对应后端 | 前端要点（见 学习文档/week10-streaming-react.md） |
|---|---|---|---|
| ~~W5~~ ✅ | ~~`features/llm-chat/`~~ | ~~首个 LLM 调用路由（OpenAI 兼容）~~ | 已完成：单轮 / 多轮 / 结构化输出三个页面（见上） |
| W6 | `features/knowledge/` | embedding + 向量库 + 文档上传 | 拖拽上传、进度条、`processing/ready/failed` 异步状态轮询 |
| W7 | `features/rag/` | RAG ask | 引用角标 → 来源片段弹窗 |
| W8 | `features/tools/` | function calling | 工具调用结果卡片 |
| W9 | `features/agent/` | LangGraph | Agent 状态/节点过程 |
| W10 | `features/chat/` | `/chat/stream` SSE | **本周重头戏**，见下 |
| W11 | `features/observability/` | metrics/eval | token 用量、trace 展示 |
| W12 | 部署 | — | 环境变量、产物、httpOnly cookie 升级评估 |

## W10 SSE 的落点（课程已规定手写实现）

- 新增 `src/api/sse.ts`：**手写 `fetch + ReadableStream`** 解析 SSE 分帧
  （`event:` / `data:` + 空行分隔，注意半包粘包），不用 `EventSource`
  （它只支持 GET、不能带 Authorization 头），也不引第三方库。
- 事件协议严格对齐后端：`meta / token / sources / tool / interrupt / error / done`。
- 消息状态机：`idle / streaming / done / error / aborted`；
  `AbortController` 中断，中断信号同时让后端取消上游 LLM 调用（`request.is_disconnected()`）。
- Markdown/代码块渲染默认**不执行原始 HTML**（模型输出不可信，防 XSS）。
- 危险操作确认卡片对应周 9 的 `interrupt`，在同一对话内 resume。

## 同步步骤速查（每周做后端时）

1. 后端改了 `app/schemas.py` → 先改 `src/api/types.ts`（字段一一对照）。
2. 后端新增路由 → `src/api/` 加同名模块；路径前缀永远是 `/api/v1`。
3. 页面/交互写进本目录；路由注册到 `src/App.tsx`，导航加到
   `src/components/AppLayout.tsx` 的 `NAV_ITEMS`。
4. 总览页 `src/pages/DashboardPage.tsx` 的 `API_INVENTORY` 勾选覆盖状态。
5. `npm run typecheck` + `npm run build` 必过；再开前后端做一次浏览器冒烟。
