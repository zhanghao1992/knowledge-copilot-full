# AGENTS.md — knowledge-copilot 学习仓库工作约定

本目录是「AI 全栈 12 周」自学仓库，面向**只有前端经验、没做过后端**的学习者，边学边在
两个实战项目里落地。任何 AI 代理或人类在此工作时，请遵守以下约定。

## 目录

- `学习文档/`：12 周课程 markdown（week1…week12）+ 每周自测题参考答案（`answers/`）。
- `knowledge-copilot/`：后端主线，FastAPI + SQLAlchemy 2(async) + Postgres + Alembic + 裸 OpenAI SDK。
- `knowledge-copilot-web/`：前端，React 18 + **JavaScript(JSX)** + Vite 7 + react-router-dom 6，
  零 UI 库、零 HTTP 库（手写 fetch + CSS 变量）。
- 当前进度以 `knowledge-copilot/WEEK*-NOTES.md` 和两边 README 为准（写代码前先看最新一周）。

## 第一约定：代码必须带「教学型中文注释」（用户明确要求，长期有效）

这是学习项目，**可读性和可学性优先于简洁**。以后每周新增代码都要顺带写注释，补注释视同
功能的一部分，不算可选项。

1. **简体中文**。面向只有前端经验的读者，多用前端类比（依赖注入↔React Context、Pydantic↔Zod、
   中间件/拦截器、router↔react-router、to_thread↔Web Worker 等），恰当即可，不要硬凑。
2. 每个非空文件顶部写**模块 docstring/注释块**：① 它是干什么的 ② 在分层中的位置
   （后端：routes → service → crud → models/db）③ 关键设计「为什么这样」，而不只是「是什么」。
3. 每个类/公开函数写 docstring：职责、参数、返回值（后端可写异常/状态码）；难懂的代码行行内注释
   讲机制和常见坑。自解释的简单代码（`status_code == 200` 这类）不要堆砌废话注释。
4. 注释要讲**权衡与边界**：为什么越权返 404 不返 403、为什么 400 不重试、为什么流式报错只能进
   SSE 事件、为什么换 embedding 模型要全量 reindex、双塔 vs cross-encoder 的快准权衡等。
5. **加注释时只增注释，绝不改逻辑**：不动 import、签名、函数体、状态码、测试断言、JSX/样式。
   改完必须能通过既有的全部测试与构建（见下）。
6. 风格参考后端 `app/services/rerank.py`、`app/services/retrieval.py` 现有注释。
   后端 ruff line-length=100，注释行尽量 ≤100 字符。
7. 安全相关处点出「为什么安全」：key 只在服务端、owner_id 只取自 token 不信请求体、
   JWT payload 仅 base64 可读而签名只防篡改、密码用 argon2 慢哈希等。

## 后端约定（knowledge-copilot/）

- Python 3.12 + uv。**uv 缓存权限坑（重要）**：直接跑 uv 会报
  `Failed to initialize cache at ~/.cache/uv ... Operation not permitted`。
  每条 uv 命令前先：`export UV_CACHE_DIR="$PWD/.uv-cache"`（`.uv-cache/` 已在 .gitignore）。
- 分层铁律：`routes` 只懂 HTTP（参数/鉴权依赖/调 service·crud/序列化），业务逻辑在 service，
  数据库访问在 crud，表结构在 models。统一错误用 `app/core/errors.py` 的 `AppError`，
  响应体形如 `{"error": {...}}`；分页用 `Page[T]` 信封（items/total/skip/limit）。
- 配置走 pydantic-settings，env 前缀 `APP_`，读 `.env`；密钥绝不入库、绝不下发前端。
- DB：本地 Docker Postgres（compose.yml 为 `postgres:18`），**宿主机端口 5432**，容器名 kc-postgres；
  连接串在 `.env` 的 `APP_DATABASE_URL`。W4 时曾因 5432 被别的项目占用而改用 5434，
  现在占用者已不在、本项目已改回 5432；若端口再冲突，必须**同时**改 compose.yml 的 ports
  与 `APP_DATABASE_URL`。测试用临时文件 SQLite + `dependency_overrides`
  替换 `get_db`，不依赖真实数据库、不打真实 LLM（用 `tests/fakes.py` 的假客户端）。
- 改模型后：`alembic revision --autogenerate -m "..."` → **人工通读生成的迁移** →
  `alembic upgrade head`，并验证 `downgrade -1` 可回滚。
- LLM 原则：本周先用**裸 OpenAI SDK（AsyncOpenAI）**理解原理，LangGraph 等框架到对应周再引入，
  不提前上框架。

### 后端验证命令（改完必跑，全绿才算完）

```bash
cd knowledge-copilot
export UV_CACHE_DIR="$PWD/.uv-cache"
uv run ruff check .          # lint
uv run pytest                # 全部测试（用假 LLM，离线可跑）
```

## 前端约定（knowledge-copilot-web/）

- 手写 fetch 封装在 `src/api/client.js`：统一 baseURL、注入 Bearer token、401 清登录态、
  统一解包错误。登录态在 `src/auth/AuthContext.jsx`（token 存 localStorage），
  路由守卫用 `RequireAuth.jsx`。
- 列表页统一 loading / empty / error 三态（`components/StateViews.jsx`）。
- SSE 流式按课程刻意留到**第 10 周**用原生 fetch + ReadableStream 手写，在此之前不要引 EventSource
  之外的流式库、也不要提前实现。

### 前端验证命令

```bash
cd knowledge-copilot-web
npm run build                # 等价于 tsc 无关；JS 项目靠 vite build + 实际页面/冒烟验证
```

## 通用工作方式

- 每周产物：跑通当周练习 → 补/改测试 → 更新当周 `WEEK*-NOTES.md`（至少记录踩坑与「为什么」）
  → 更新 README 进度 → 前后端如有关联改动需同步并端到端验证。
- 提交信息用 Conventional Commits；未经用户明确要求不要自行 `git commit`。
- 真实 API key、真实 LLM 实验需用户在场或确认；自动化测试一律用 mock/假实现，不花真实费用。
