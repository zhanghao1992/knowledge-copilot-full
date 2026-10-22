# knowledge-copilot（知识副驾）

AI 全栈 12 周学习的主线项目：一个「喂文档就能问答」的 RAG + Agent 应用。
每周往上长一层，路线见上层目录 [`../学习文档/README.md`](../学习文档/README.md)。

当前进度：**第 5 周 · 第一次调用大模型**（OpenAI 兼容协议 × DeepSeek：裸 AsyncOpenAI、多轮、SSE 流式、结构化输出、错误分类/重试、usage 记账）。

## 技术栈（当前）

- Python 3.12（uv 已 pin 到 `.python-version`）
- FastAPI + Uvicorn
- Pydantic v2 / pydantic-settings（入参校验 + 配置）
- SQLAlchemy 2（async ORM）+ Alembic（迁移）+ asyncpg（Postgres）/ aiosqlite（测试）
- argon2（pwdlib）密码哈希 + PyJWT 签发/校验 token
- openai（AsyncOpenAI，OpenAI 兼容协议指向 DeepSeek）+ tiktoken（本地 token 估算）
- Postgres 16+（本地用 Docker Compose）；测试用临时 SQLite
- ruff（lint/format）、pytest（当前 **49 个测试全绿**）

## 目录结构

```
app/
  main.py                 # 入口：lifespan（含 engine.dispose）、CORS、统一错误、路由注册
  models.py               # ORM：User / Document / Conversation / Message（外键均 ON DELETE CASCADE）
  db.py                   # async engine、SessionLocal、get_db（事务依赖，成功自动 commit）
  schemas.py              # Pydantic 契约：auth / Document / chat / Conversation / Message / DocumentTags
  core/
    config.py             # 环境变量（APP_ 前缀，读 .env）：database_url/secret_key/llm_*
    errors.py             # 统一业务错误 AppError
    security.py           # argon2 哈希校验 + JWT 签发/解析
  crud/                   # 数据访问层（只懂 DB，不懂 HTTP）
    user.py               #   用户 CRUD、邮箱唯一、list_with_document_count（JOIN 聚合）
    document.py           #   文档 CRUD，所有查询都带 owner_id（属主隔离）
    chat.py               #   会话/消息 CRUD，会话查询都带 user_id（属主隔离）
  services/
    llm.py                # LLM 集中封装：AsyncOpenAI、错误映射、有限重试、tiktoken、结构化输出
  middleware/
    request_log.py        # 请求日志中间件
  api/
    deps.py               # get_db / get_current_user（JWT）/ require_role（RBAC）/ get_llm_client
    routes/
      health.py           # GET  /api/v1/health
      echo.py             # POST /api/v1/echo、GET /api/v1/hello
      auth.py             # POST /auth/register、/auth/login、GET /auth/me
      documents.py        # /documents REST 五接口（全部需登录 + 属主隔离）
      admin.py            # GET /admin/users（仅 admin，OUTER JOIN+COUNT）
      chat.py             # /chat、/chat/stream、/chat/tags、/conversations（多轮 + SSE）
alembic/                  # 迁移环境（async），versions/ 里是迁移脚本
scripts/
  nplus1_demo.py          # N+1 对照实验：懒加载 1+N / selectinload 2 / 聚合 1
  security_check.sh       # 真实 HTTP 越权（IDOR）/RBAC 实验脚本
  llm_experiments.py      # 第5周真实 LLM 实验（首调/usage/算钱、错误、temperature、token 对照）
tests/                    # pytest（TestClient + 临时 SQLite + 依赖覆盖，LLM 全 mock）
compose.yml              # 本地 Postgres（宿主机 5432 -> 容器 5432，库名 knowledge-copilot）
.env.example              # 复制成 .env 使用，.env 不进 git
```

## 数据模型

- `users`：id、email（唯一）、name、hashed_password、role（`user`/`admin`，默认 user）、created_at
- `documents`：id、title、content、owner_id（外键 → users.id，`ON DELETE CASCADE`）、created_at
- `conversations`：id、title、user_id（外键 → users.id，`ON DELETE CASCADE`）、created_at
- `messages`：id、conversation_id（外键 → conversations.id，`ON DELETE CASCADE`）、role、
  content、prompt_tokens、completion_tokens、created_at
- 删用户级联删其文档与会话；删会话级联删其消息（已在 Postgres 上实测外键与迁移回滚）。

## 接口（第 4 周）

| 方法 | 路径 | 说明 | 状态码 |
|---|---|---|---|
| POST | `/api/v1/auth/register` | 注册（邮箱密码，argon2 哈希存库） | 201 / 409 / 422 |
| POST | `/api/v1/auth/login` | 登录，返回 JWT（邮箱不存在/密码错统一 401 防枚举） | 200 / 401 |
| GET | `/api/v1/auth/me` | 当前登录用户 | 200 / 401 |
| GET | `/api/v1/documents` | 我的文档分页 | 200 / 401 |
| POST | `/api/v1/documents` | 建文档（**owner 取自 token，body 里的 owner_id 被忽略**） | 201 / 401 |
| GET/PATCH/DELETE | `/api/v1/documents/{id}` | 属主内 CRUD；访问他人资源统一 **404**（不泄露存在性） | 200/204/404 |
| GET | `/api/v1/admin/users` | 全部用户 + 文档数，仅 role=admin | 200 / 403 |

## 接口（第 5 周 · LLM，全部需登录）

| 方法 | 路径 | 说明 | 关键状态码 |
|---|---|---|---|
| POST | `/api/v1/chat` | 单轮对话，返回 answer/finish_reason/usage/估算 token | 200 / 401 / 4xx LLM |
| POST | `/api/v1/chat/stream` | 单轮 SSE 流式：`data:{delta}` 逐帧 + `data:[DONE]`，错误进 `event:error` | 200 |
| POST | `/api/v1/chat/tags` | 结构化输出 `DocumentTags`（summary/tags/category） | 200 / 422 |
| POST | `/api/v1/conversations` | 新建会话（属主=登录用户） | 201 |
| GET | `/api/v1/conversations` | 我的会话分页 | 200 |
| GET | `/api/v1/conversations/{id}/messages` | 某会话全部消息；他人会话统一 404 | 200 / 404 |
| POST | `/api/v1/conversations/{id}/messages` | 多轮对话（历史全量拼接，落库 user+assistant+usage） | 201 / 404 |
| POST | `/api/v1/conversations/{id}/stream` | 多轮 SSE 流式（独立短事务，避免流式期间占住写事务） | 200 / 404 |

LLM 错误统一信封：`llm_unauthorized(401)` / `llm_rate_limited(429)` /
`llm_bad_request(400，不重试)` / `llm_unavailable(504，超时)` /
`llm_upstream_error(502)` / `llm_invalid_output(422)`。

## 快速开始

```bash
# 1) 装依赖
uv sync

# 2) 准备配置与数据库
cp .env.example .env          # 按需改 APP_DATABASE_URL / APP_SECRET_KEY / APP_LLM_API_KEY
docker compose up -d db       # 本地 Postgres（宿主机端口 5432，库名 knowledge-copilot）
uv run alembic upgrade head   # 建表（迁移脚本在 alembic/versions）
#   真实调用大模型需在 .env 填 APP_LLM_API_KEY（DeepSeek key），否则 chat 接口返回 401

# 3) 起开发服务器（热重载）
uv run uvicorn app.main:app --reload
#   Swagger：http://127.0.0.1:8000/docs（8000 被占就换 --port）

# 4) 试一下
curl -X POST localhost:8000/api/v1/auth/register \
  -H 'Content-Type: application/json' \
  -d '{"email":"a@x.com","password":"pw123456","name":"A"}'
# 登录拿 token
TOKEN=$(curl -s -X POST localhost:8000/api/v1/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"email":"a@x.com","password":"pw123456"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')
curl localhost:8000/api/v1/documents -H "Authorization: Bearer $TOKEN"
```

## 实验脚本

```bash
# N+1 对照（默认 SQLite 内存库；NPLUS1_URL 可指向 Postgres）
PYTHONPATH=. uv run python scripts/nplus1_demo.py
#   懒加载 6 条(1+N) / selectinload 2 条 / JOIN+COUNT 1 条

# 真实 HTTP 越权实验（先起服务）
BASE_URL=http://127.0.0.1:8000/api/v1 bash scripts/security_check.sh

# 第 5 周：真实 LLM 实验（先在 .env 填 APP_LLM_API_KEY）
PYTHONPATH=. uv run python scripts/llm_experiments.py all
#   first：打印完整返回/usage 并按价目算钱；errors：错key/超时/超窗；
#   temperature：0 vs 1 各 5 次；tokens：tiktoken 估算 vs 真实 usage
```

## 数据库迁移（Alembic）

```bash
uv run alembic revision --autogenerate -m "描述"   # 生成后务必人工通读
uv run alembic upgrade head                        # 升级
uv run alembic downgrade -1                        # 回滚上一版
uv run alembic current                             # 当前版本
```

## 质量检查

```bash
uv run ruff check .          # lint
uv run ruff format .         # 格式化
uv run pytest                # 测试（用临时 SQLite，不依赖 Docker）
```

## 已完成清单

### 第 1 周 · Python + FastAPI 起步
- [x] 跑通 `/health`，热重载，`/docs` Swagger
- [x] `POST /echo` + 非法 JSON 自动 422；`Depends` 注入 request_id
- [x] pydantic-settings 读 `.env`；`.env` 进 `.gitignore`
- [x] 全局异常处理 `AppError` → `{error:{code,message}}`
- [x] ruff + pytest

### 第 2 周 · HTTP/REST 与分层
- [x] notes REST 五接口，状态码用对（200/201/204/404/409/422）
- [x] 分页 `skip/limit/total`；PATCH 局部更新语义
- [x] route → service 分层；请求日志中间件；CORS

### 第 3 周 · 关系数据库与 SQL（纯 SQL，不接 ORM）
练习在 [`sql/week3/`](./sql/week3/README.md)。
- [x] 建表约束/级联、JOIN/聚合、索引 EXPLAIN、事务；SQLite + Postgres 双跑通

### 第 4 周 · ORM 与认证授权
- [x] SQLAlchemy 2 async：engine/会话/事务依赖 `get_db`（成功自动 commit）
- [x] User/Document ORM 模型，属主外键 `ON DELETE CASCADE`（已实测级联）
- [x] Alembic async 迁移：autogenerate + 人工通读 + upgrade/downgrade 回滚闭环
- [x] CRUD 层；文档所有查询带 owner_id；N+1 三方案对照（6/2/1 条 SQL）
- [x] argon2 密码哈希；注册/登录/JWT 签发解析；登录失败统一 401 防邮箱枚举
- [x] `get_current_user` 登录保护 + `require_role` RBAC（admin 接口）
- [x] 防 IDOR：owner 只取自 token（body owner_id 被忽略），越权统一 404
- [x] 测试 25 个（auth/documents/admin，临时 SQLite + 依赖覆盖）；HTTP 越权脚本 8/8 通过

### 第 5 周 · 第一次调用大模型（OpenAI 兼容协议 × DeepSeek）
- [x] `AsyncOpenAI` 服务层集中封装（timeout=30），裸调理解原理（不上 LangGraph）
- [x] `POST /chat` 单轮 + `/conversations` 多轮（历史全量拼接，证明模型无状态）
- [x] conversations/messages 两表 + Alembic 迁移（Postgres 验 upgrade/downgrade 闭环）
- [x] 会话属主隔离（复用 *_for_user，越权 404 统一信封；已实测）
- [x] SSE 流式（单轮/多轮）：delta 帧 + [DONE]，错误只能 `event:error`（头已 200 不能改 500）
- [x] 结构化输出 `/chat/tags`：优先 beta.parse，降级 JSON mode + Pydantic 校验，失败回灌重试
- [x] 错误分类映射 + 有限指数退避重试（只重试 429/5xx/超时，400/401 不重试）
- [x] usage（prompt/completion tokens）落 messages 表；tiktoken 本地估算（与真实 usage 对照）
- [x] 测试 49 个（chat 15 + llm 服务 9，全部 FakeLLM/假 SDK，不打真实网络）
- [x] `scripts/llm_experiments.py`（错key 401 / 短超时已在无 key 下实测；首调算钱/超窗/temperature 待真实 key）
