# knowledge-copilot-web（知识副驾 · Web 端）

[`../knowledge-copilot`](../knowledge-copilot) FastAPI 后端的配套前端，前后端**同周同步升级**。
当前覆盖：**第 5 周 · 第一个 LLM API**（登录注册、JWT 鉴权、文档 CRUD、属主隔离、管理员页，
加上单轮问答、多轮会话、结构化输出三个 LLM 页面）。

> 第 10 周课程（`../学习文档/week10-streaming-react.md`）会在本工程上演进：
> SSE 流式问答、打字机渲染、AbortController 中断、Agent 过程可视化——本工程已为此预留位置（见 `src/features/README.md`）。

## 技术栈

- React 18 + TypeScript（strict）
- Vite 7（开发代理 `/api → 127.0.0.1:8000`）
- React Router 6
- **零 UI 框架 / 零 HTTP 库**：手写 fetch 客户端 + CSS 变量设计令牌，
  和后端教学风格保持一致——每一层都能读懂，第 10 周手写 SSE 时只需要再加一个 `sse.ts`。

## 快速开始

需要两个终端：

```bash
# 终端 1：后端（在 ../knowledge-copilot）
cd ../knowledge-copilot
uv run uvicorn app.main:app --reload          # http://127.0.0.1:8000

# 终端 2：前端（本目录）
npm install
npm run dev                                   # http://127.0.0.1:5173
```

浏览器打开 http://127.0.0.1:5173 ，先注册账号。
开发期 API 请求走 Vite 代理（见 `vite.config.ts`），无 CORS 问题；
后端 `APP_CORS_ORIGINS` 默认也已放行 `http://localhost:5173`（注意：Vite 输出的是 127.0.0.1，
两条路都已覆盖——代理同源 + CORS 放行 localhost）。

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

后端换端口启动时（如 8001），用 `BACKEND_PORT=8001 npm run dev` 覆盖代理目标。

## 目录结构

```
src/
  main.tsx                # 入口
  App.tsx                 # 路由表（对照后端路由）
  api/
    client.ts             # fetch 封装：Bearer 注入、统一错误、401 全局登出
    types.ts              # ★ 后端 schemas.py 的 TS 镜像（同步第一锚点）
    auth.ts documents.ts admin.ts echo.ts health.ts
    chat.ts                # W5：/chat、/chat/tags、/conversations（非流式；SSE 在 W10）
  auth/
    AuthContext.tsx       # 登录态：token 持久化 + /auth/me hydrate + RBAC 判断
  components/
    AppLayout.tsx         # 侧栏 + 顶栏框架（NAV_ITEMS 对照后端能力）
    RequireAuth.tsx       # 登录守卫 + RequireAdmin（前端 UX，后端另有强制校验）
    Modal.tsx             # 模态框 / ConfirmDialog
    Pagination.tsx        # skip/limit/total 分页（对照后端 Page[T]）
    StateViews.tsx        # Loading / ErrorState / EmptyState
    Toast.tsx             # 轻提示
  pages/
    auth/                 # 登录、注册
    DashboardPage.tsx     # 总览：健康状态 + 接口×前端覆盖清单 + 12 周路线
    documents/            # 我的文档（REST 五接口完整闭环）
    admin/                # 用户管理（仅 admin）
    echo/                 # /echo /hello /health 接口演练
  features/
    llm-chat/             # W5：单轮问答 / 多轮会话 / 结构化输出（见 features/README.md）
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
6. **LLM（W5）**：本周只接非流式接口；模型错误（key/限流/超时/结构化失败）同样是统一错误信封，
   前端按普通 `ApiError` 展示。`finish_reason !== "stop"` 用 warning 样式提示可能被截断；
   `estimated_prompt_tokens` 只是 tiktoken 估算，记账只认真实 usage。打字机流式在 W10。

## 质量检查

```bash
npm run typecheck     # tsc --noEmit（strict + noUnusedLocals）
npm run build         # 类型检查 + 生产构建到 dist/
npm run preview       # 本地预览构建产物
```

## 前后端同步升级流程（每周）

1. 后端 `app/schemas.py` 改动 → 同步改 `src/api/types.ts`。
2. 后端新增路由 → `src/api/` 加模块；页面进 `src/features/` 或 `src/pages/`。
3. 挂路由 `src/App.tsx` + 导航 `AppLayout.tsx` + 总览覆盖清单 `DashboardPage.tsx`。
4. `npm run typecheck && npm run build`，然后浏览器冒烟（注册→登录→建文档→越权验证）。
5. 后端若改鉴权/错误信封等横切约定，先改 `docs/api-mapping.md`。
