# knowledge-copilot-web（知识副驾 · Web 端）

[`../knowledge-copilot`](../knowledge-copilot) FastAPI 后端的配套前端，前后端**同周同步升级**。
当前覆盖：**第 10 周 · SSE 全栈联调 + 异步文档上传（主体完成）**（登录注册、JWT 鉴权、
文档 CRUD、属主隔离、管理员页、单轮问答、多轮会话、结构化输出、混合检索知识库问答、
W8 工具 Agent、W9 图编排，加上本周的流式问答页：手写 `fetch + ReadableStream`
逐帧分帧、打字机、停止生成、工具过程时间线、interrupt 确认卡片、引用角标、失败重试；
后半轮又补上文档拖拽上传、XHR 上传进度、`processing/ready/failed` 三态轮询与失败重建索引）。

> 本周课程见 `../学习文档/week10-streaming-react.md`，实现细节与真机记录见
> 后端 `WEEK10-NOTES.md`。W10 两个尾巴均已清（2026-11-30）：
> 「Markdown 富文本渲染」补齐——所有模型输出统一走
> `src/components/Markdown.jsx`（react-markdown v10，默认安全：夹生 HTML
> 只显示为文本、不挂 rehype-raw），并加了 `npm run check:markdown`
> 安全回归门禁；「真实 LLM 流式冒烟」也用 DeepSeek 真 key 三层验证通过
> （记录见后端 `WEEK10-NOTES.md` 第十节，含一次抓修 confirm 节点缺帧 bug）。
>
> W11 后端已交付 pgvector 骨架、eval 进 CI 与可插拔 tracing（细节见后端
> `README.md` / `WEEK11-NOTES.md`）；CI 把 `npm run check:sse` /
> `npm run check:markdown` 与 `npm run build` 纳入每次 PR 的必过门禁。

## 技术栈

- React 18 + **JavaScript（JSX）**：不使用 TypeScript，靠约定 + 运行时保证；
  后端 Pydantic schema 是接口形状的唯一事实来源（见 `docs/api-mapping.md`）
- Vite 7（开发代理 `/api → 127.0.0.1:8001`）
- React Router 6
- **零 UI 框架 / 零 HTTP 库 / 零 SSE 库**：手写 fetch 客户端 + CSS 变量设计令牌，
  W10 又手写了 `sseProtocol.js`（纯分帧）+ `sse.js`（fetch + ReadableStream IO），
  不用 EventSource（只支持 GET、不能带 Authorization 头），每一层都能读懂。
- **唯一的渲染依赖：react-markdown v10**（W10 选做补齐）。它是 Markdown 语法解析器
  而非 UI 组件库，且默认安全（Markdown 里的原生 HTML 转纯文本、`javascript:` 链接
  被默认 urlTransform 剥离）；**故意不装 rehype-raw**。所有 LLM 输出只从
  `components/Markdown.jsx` 这一个出口渲染。

## 快速开始

需要两个终端：

```bash
# 终端 1：后端（在 ../knowledge-copilot）
cd ../knowledge-copilot
uv run uvicorn app.main:app --reload --port 8001   # http://127.0.0.1:8001

# 终端 2：前端（本目录）
npm install
npm run dev                                        # http://127.0.0.1:5174
```

浏览器打开 http://127.0.0.1:5174 ，先注册账号。
开发期 API 请求走 Vite 代理（见 `vite.config.js`），无 CORS 问题。
后端换端口时用 `BACKEND_PORT=8010 npm run dev` 覆盖代理目标。

想体验管理员页，把账号在数据库里提权：

```sql
UPDATE users SET role='admin' WHERE email='you@example.com';
```

重新登录即可看到「用户管理」入口。

## 环境变量

复制 `.env.example` 为 `.env.local`：

| 变量 | 默认 | 说明 |
|---|---|---|
| `VITE_API_BASE_URL` | `/api/v1` | API 前缀。开发留默认走代理；生产可写完整域名，如 `https://api.example.com/api/v1` |

后端换端口启动时（如 8010），用 `BACKEND_PORT=8010 npm run dev` 覆盖代理目标。

## 目录结构

```
src/
  main.jsx                # 入口
  App.jsx                 # 路由表（对照后端路由）
  api/
    client.js             # fetch 封装：Bearer 注入、统一错误、401 全局登出
                          # （接口形状对照后端 schemas.py，见 docs/api-mapping.md）
    auth.js admin.js echo.js health.js
    documents.js          # W4 CRUD + W10 异步上传/状态轮询/重建索引（XHR 上传进度）
    chat.js               # W5：/chat、/chat/tags、/conversations（含两个老格式 SSE 端点）
    rag.js                # W6/W7：/rag/ask（answer + sources 引用）
    tools.js              # W8：/agent/chat（工具循环 steps）
    graph.js              # W9：/graph/chat、/graph/resume、/graph/state/{thread_id}
    sseProtocol.js        # W10：SSE 纯解析（按 \n\n 分帧、保留半包，零环境依赖）
    sse.js                # W10：fetch + ReadableStream 手写流式客户端（POST + Bearer + abort）
    stream.js             # W10：/graph/chat/stream、/graph/resume/stream 业务接口
  auth/
    AuthContext.jsx       # 登录态：token 持久化 + /auth/me hydrate + RBAC 判断
  components/
    AppLayout.jsx         # 侧栏 + 顶栏框架（NAV_ITEMS 对照后端能力）
    RequireAuth.jsx       # 登录守卫 + RequireAdmin（前端 UX，后端另有强制校验）
    Modal.jsx             # 模态框 / ConfirmDialog
    Pagination.jsx        # skip/limit/total 分页（对照后端 Page[T]）
    StateViews.jsx        # Loading / ErrorState / EmptyState
    Toast.jsx             # 轻提示
  pages/
    auth/                 # 登录、注册
    DashboardPage.jsx     # 总览：健康状态 + 接口×前端覆盖清单 + 12 周路线
    documents/            # 我的文档（CRUD + 拖拽上传 / 进度 / 三态轮询 / 失败重试）
    admin/                # 用户管理（仅 admin）
    echo/                 # /echo /hello /health 接口演练
  features/
    llm-chat/             # W5：单轮问答 / 多轮会话 / 结构化输出（见 features/README.md）
    rag/                  # W6/W7：知识库问答（混合检索 + sources）
    tools/                # W8：工具 Agent 问答 + 每一步工具调用过程卡片
    graph/                # W9：图编排问答 + 节点时间线 / 审批卡片 / 快照
    stream/               # W10：SSE 流式问答（打字机 / 停止 / 时间线 / 审批卡片）
  scripts/
    check-sse-protocol.mjs # W10：半包/粘包回归（13 组，零依赖，直接 import 生产代码）
  # 后续周次功能落点（features/README.md 里有逐周映射表）
  styles/                 # index.css 设计令牌 + app.css 布局
```

## 与后端的关键约定（务必保持一致）

详见 [`docs/api-mapping.md`](./docs/api-mapping.md)。速览：

1. **错误信封**：业务错误是 `{"error":{"code","message"}}`；参数错误是 FastAPI 422
   `{"detail":[{loc,msg}]}`，client 已分别处理。
2. **认证**：`Authorization: Bearer <jwt>`；登录失败统一文案「邮箱或密码错误」（后端防枚举，
   前端也不做「邮箱是否已注册」的差异化提示）。
3. **属主隔离**：创建/更新请求体永远不带 `owner_id`（后端 `extra="ignore"` 会丢弃，
   但前端也不发）；越权访问他人文档后端返回 **404 而非 403**，UI 同样按「不存在」处理。
4. **分页**：`skip/limit/total`，limit 范围 1~100。
5. **PATCH 语义**：字段缺省或 `null` 表示不改；编辑页只提交真正改动的字段。
6. **LLM（W5）**：非流式接口；模型错误（key/限流/超时/结构化失败）同样是统一错误信封，
   前端按普通 `ApiError` 展示。`finish_reason !== "stop"` 用 warning 样式提示可能被截断。
   打字机流式在 W10。
7. **RAG（W7）**：`/rag/ask` 返回 `answer` + `sources[]`，sources 的 `index` 与答案里的
   `[n]` 行内引用对齐；`hit_count=0` 时后端直接拒答（两路检索皆空），UI 提示资料不足。
8. **工具 Agent（W8）**：`POST /agent/chat` 返回 `answer` + `steps[]` + `truncated`；
   `steps[].arguments` 是模型给出的原始 JSON 字符串（可能是坏参数），`steps[].ok=false`
   表示错误已结构化回灌给模型、HTTP 仍是 200。前端只发 `message/history/max_iterations`，
   **不传 user_id**；history 只含 user/assistant，system 提示由服务端注入。
   本页面 steps 一次性返回（非流式）；W10 已在 `/stream` 页用 SSE 逐帧推送。
9. **图编排（W9）**：`POST /graph/chat` 返回 `thread_id` + `status`（done / interrupted）
   + `steps[]`（节点级 `iteration/node/detail`）。`thread_id` 是 checkpoint 主键，
   前端原样保存并在续接、审批、查快照时原样带回；后端自动加 `u{用户id}:` 前缀做属主隔离，
   且加前缀是**幂等**的（否则回传时会变成 `u1:u1:xxx` 找不到断点）。
   `status=interrupted` 时 `interrupt.action` 是待确认动作，用 `POST /graph/resume`
   送 `approved` / `denied`；没有待审批点时后端回 400 `no_pending_interrupt`。
   `GET /graph/state/{thread_id}` 返回 `next[] / iterations / messages / pending_action`，
   页面用它展示「图停在哪」。前端依然不传 `user_id`。
10. **SSE 流式（W10）**：`POST /graph/chat/stream` / `resume/stream` 返回
    `text/event-stream`，7 类事件 `meta / token / sources / tool / interrupt / error / done`，
    每帧 `event: X\ndata: {单行 JSON}\n\n`。**流开始后 HTTP 状态码已定**，上游错误只能
    是 `event: error`；`done.finish_reason === "error"` 时前端才给「重试」。
    `meta.thread_id` 必须保存，`interrupt` 卡片 resume 时原样带回（换 id 找不到断点）。
    点「停止生成」用 `AbortController.abort()`，后端 `request.is_disconnected()` 会
    取消上游模型调用。模型输出一律文本节点渲染，不用 `dangerouslySetInnerHTML`。
11. **异步文档上传（W10 后半轮）**：`POST /documents/upload` 走 multipart，
    返回 **202 而非 201**（只建了 `processing` 占位行，索引还没做），响应里的
    `poll_url` 直接拿去轮询 `GET /documents/{id}/status`；`terminal=true` 才停，
    `processing` 时按 `poll_after_ms` 续问。列表中所有 processing 行**合并成一次
    定时轮询**，组件卸载清 timer。`src/api/documents.js` 的 `uploadDocument()` 用
    `XMLHttpRequest` 而非统一 fetch——fetch 没有上传进度事件，百分比只能靠
    `xhr.upload.onprogress`；token / 401 / 错误信封仍复用 `client.js` 同一套辅助。
    失败行给「重建索引」按钮（`POST /documents/{id}/reindex`），正文为空时后端回 400。
    完整契约见 `docs/api-mapping.md` 第 8 节。

## 质量检查

```bash
npm run build         # 生产构建到 dist/（无 TS 编译步骤，vite 直接打包 JSX）
npm run check:sse     # SSE 分帧回归：13 组（半包/粘包/CRLF/心跳/坏帧）
npm run check:markdown # Markdown 安全回归：8 项（夹生 HTML/伪协议/流式半成品）
npm run preview       # 本地预览构建产物
```

没有 TypeScript 类型检查；形状一致性靠 `docs/api-mapping.md` 对照 + 浏览器冒烟保证。

## 前后端同步升级流程（每周）

1. 后端 `app/schemas.py` 改动 → 同步改 `docs/api-mapping.md`（接口形状的唯一对照表）。
2. 后端新增路由 → `src/api/` 加模块；页面进 `src/features/` 或 `src/pages/`。
3. 挂路由 `src/App.jsx` + 导航 `AppLayout.jsx` + 总览覆盖清单 `DashboardPage.jsx`。
4. `npm run build`，然后浏览器冒烟（注册→登录→建文档→越权验证）。
5. 后端若改鉴权/错误信封等横切约定，先改 `docs/api-mapping.md`。
