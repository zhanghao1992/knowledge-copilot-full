# knowledge-copilot（知识副驾）

AI 全栈 12 周学习的主线项目：一个「喂文档就能问答」的 RAG + Agent 应用。
每周往上长一层，路线见上层目录 [`../学习文档/README.md`](../学习文档/README.md)，
配套前端见 [`../knowledge-copilot-web/README.md`](../knowledge-copilot-web/README.md)。

当前进度：**第 12 周 · Langfuse 云观测已接入；W11 观测 / eval 进 CI / 向量库骨架已落地**。
W10 的 SSE 全栈联调、异步文档上传与真实 LLM 流式冒烟均已完成
（2026-11-30 DeepSeek 真 key 三层验证；冒烟还抓出 resume 后气泡空白的
confirm 节点缺帧 bug 并修复，细节见 [`WEEK10-NOTES`](WEEK10-NOTES.md) 第十节）。

W11 按三次拍板推进，决策与踩坑见 [`WEEK11-NOTES`](WEEK11-NOTES.md)：
1. **pgvector** W11 只交付「开关 + 新实现 + DDL / 搬迁脚本 + 离线单测」，
   W12 已完成真库四步与召回 A/B（Recall@4/MRR 持平，见 WEEK12-NOTES 第六节）；
2. **eval 进 CI**：PR 只跑确定性四项，真实 embedding 的检索 eval 放
   `push main` / 每日夜间 / 手动触发，掉分或噪声召回即 fail，全程零 LLM 费用；
3. **Langfuse** W11 先做可插拔 tracing 接口（noop / memory），W12 已补
   `LangfuseTracer` 上云：langfuse 5.x OTLP 上报、父子 span 对齐、
   usage / 脱敏映射；凭据只进环境变量（详见「第 12 周 · Langfuse 云接入」）。

上一周：**第 9 周 · LangGraph 图编排**（显式状态图替代 W8 手写循环：节点/条件边 →
checkpoint 持久化 → interrupt 人机审批 → 从断点 resume；另完成 MCP 半天必修）。
W1–W9 前后端同周同步，接口契约以 `app/schemas.py` + 前端 `docs/api-mapping.md` 为唯一事实来源。
W7 及以前的检索管线见「RAG 检索管线」，W8 工具循环见「工具 Agent（W8）」，
本周新增能力见「第 9 周 · 图编排 Agent」。

> 每周的踩坑与「为什么」写在 [`WEEK4-NOTES`](WEEK4-NOTES.md) / [`WEEK5-NOTES`](WEEK5-NOTES.md) /
> [`WEEK6-NOTES`](WEEK6-NOTES.md) / [`WEEK7-NOTES`](WEEK7-NOTES.md)，本文只放「现在是什么」。

## 技术栈（当前）

- Python 3.12 + uv（`.python-version` 已 pin）
- FastAPI + Uvicorn；Pydantic v2 / pydantic-settings（HTTP 入参与 LLM 出参都校验）
- SQLAlchemy 2（async ORM）+ Alembic（迁移）+ asyncpg（应用 async 通道）
  / psycopg3（W12 pgvector 同步执行器，连接池）/ aiosqlite（测试）
- `pwdlib[argon2]`（Argon2 慢哈希）+ PyJWT（登录与鉴权）
- `openai`（AsyncOpenAI，OpenAI 兼容协议指向 DeepSeek）+ tiktoken（本地 token 估算）
- **Embedding**：sentence-transformers + 本地 `BAAI/bge-small-zh-v1.5`（512 维，走 hf-mirror）
- **向量库**：Chroma（持久化 `./chroma_db`，默认）或 **pgvector**（W12 已接真库，
  `APP_VECTOR_BACKEND=pgvector` 切换，HNSW 余弦索引，A/B 与精确基线持平）；
  **关键词索引**：rank-bm25 + jieba（`./data/bm25_corpus.json`，不随后端切换）
- **重排**：`BAAI/bge-reranker-v2-m3`（cross-encoder，惰性加载，默认关）
- **文档解析**：pymupdf（PDF）/ python-docx（docx），为 W10 文件上传铺路
- Postgres 18（本地 Docker Compose）；测试用临时文件 SQLite
- LangGraph 1.2.x（状态图）+ `AsyncSqliteSaver`（checkpoint）+ FastMCP 3.x / MCP 1.x（工具协议）
- langfuse 5.x（OTel 原生 SDK）：可插拔 tracing 的云后端，默认 `noop` 不启用
- ruff（lint）、pytest（当前 **251 个测试全绿**，假 LLM / 假向量库 / 假工具客户端 /
  内存 checkpoint，离线零费用）；GitHub Actions CI + 本地一键 `scripts/ci-local.sh`

## 目录结构

```
app/
  main.py                 # 入口：lifespan、CORS、请求日志、统一错误、挂总路由
  schemas.py              # Pydantic 契约：auth / document / chat / rag / Page[T]
  db.py                   # async engine、SessionLocal、get_db（事务依赖，成功自动 commit）
  models/                 # W6 起由单文件拆成包（再导出，外部 import 不变）
    base.py enums.py user.py document.py chat.py
  core/
    config.py             # APP_ 前缀读 .env；prod 弱密钥/localhost CORS 直接 fail-fast
    errors.py             # 统一业务错误 AppError
    security.py           # 密码哈希校验 + JWT 签发/解析
  api/
    deps.py               # get_current_user(JWT) / require_role / get_llm_client / get_reranker
    routes/
      __init__.py         # 路由聚合：所有子路由统一挂 /api/v1（类似 axios baseURL）
      health.py echo.py auth.py admin.py documents.py chat.py rag.py
      agent.py graph.py stream.py    # W8 工具 / W9 图 / W10 SSE 流式
  crud/                   # 数据访问层（只懂 DB，不懂 HTTP）
    user.py document.py chat.py
  services/               # 业务逻辑层
    llm.py                #   W5：AsyncOpenAI、错误分类、有限重试、结构化输出
    chat_service.py       #   W5：多轮会话编排
    embedding.py          #   W6：本地 bge，同步 CPU 推理用 to_thread 不堵事件循环
    vector_store.py       #   W6：Chroma 持久化 + 内存实现（测试用）；W11 加后端开关
    pg_executor.py        #   W12：pgvector 真库同步执行器（psycopg3 + 连接池）
    pgvector_store.py     #   W11 pgvector 实现 / W12 接真执行器（:name SQL 零改动）
    chunking.py           #   W6/W7：字符滑窗 → 结构化父子块（#/## 标题切节）
    ingest_service.py     #   W6/W7：切块 → embedding → 两套索引；W10 加后台任务状态机
    keyword_index.py      #   W7：BM25Okapi + jieba、按 owner 文档数自适应下限
    retrieval.py          #   W7：相关性过滤、RRF 融合、两路共识门控
    rerank.py             #   W7：cross-encoder 重排（开关控制，默认关）
    query_rewrite.py      #   W7：追问改写成自包含问题，失败静默回退
    context_budget.py     #   W7：先丢最不相关父块，再句子级压缩
    doc_loader.py         #   W7：md/txt/PDF/docx 解析（W10 文件上传已接入）
    rag_service.py        #   W6/W7：在线段，双路召回 → 去重到父节 → 拼 prompt → LLM
    tools.py              #   W8：工具说明书 / Pydantic 白名单 / 执行（身份注入）
    tool_client.py        #   W8：裸 AsyncOpenAI + tools 参数（ToolCallingLLM）
    tool_loop.py          #   W8：手写工具循环 + 按轮次组的最小滑窗
    graph_state.py        #   W9：AgentState（add_messages / operator.add reducer）
    graph_agent.py        #   W9：四节点状态图 / 条件边 / GraphService / 两道熔断
    mcp_kb.py             #   W9：FastMCP 工具服务 + stdio 工具说明书
    sse.py                #   W10：7 类事件的帧格式 / 映射（协议层，不碰 HTTP）
    tool_stream.py        #   W10：流式工具调用客户端（tool_calls 分片按 index 累积）
    #   graph_agent.py 的 GraphService.stream() 把 astream 转成事件流；
    #   W9 的 ainvoke 路径不变，get_stream_writer() 在其下是 no-op
  eval/metrics.py          # W7：Recall@k / MRR 等指标
  observability/tracing.py  # W11：可插拔 Tracer / span / 脱敏（noop + memory）
  observability/langfuse_tracer.py # W12：Langfuse 云后端（OTLP 上报 + 脱敏）
  middleware/request_log.py # W11：trace 根 + X-Request-Id 统一
alembic/versions/         # 4 个迁移：建表 / conversations+messages / status / 异步进度
scripts/week11_pgvector_* # pgvector DDL（仅 PG 执行）+ Chroma 搬迁脚本（--apply 已在 W12 跑通）
scripts/week12_pgvector_ab.py # W12：真库 vs 内存精确基线 Recall@4/MRR A/B（跑完即 DROP 临时表）
scripts/ci-local.sh       # W11：本地一键复现 CI（含检索 eval 门禁）
scripts/week12_langfuse_smoke.py # W12：Langfuse 本地 OTLP / 真云链路冒烟
scripts/                  # 实验与评估脚本（见下）
evals/
  rag_qa.jsonl            # W7 黄金问答集 17 条（12 独立 + 2 追问 + 3 无答案）
  corpus/秘银员工手册.md  # 评估语料
  last_retrieval_metrics.json       # 上次 eval 结果，供改动前后 diff
  baseline_retrieval_metrics.json   # W11：CI 门禁基线，改检索代码掉分即 fail
.github/workflows/ci.yml  # W11：ruff / pytest / check:sse / build / 检索 eval
compose.yml               # 本地 Postgres（宿主 5432 → 容器 5432），容器名 kc-postgres
.env.example              # 复制成 .env 使用，.env 不进 git
```

## 数据模型

- `users`：id、email（唯一）、name、hashed_password、role（`user`/`admin`）、created_at
- `documents`：id、title、content、owner_id（→ users.id，`ON DELETE CASCADE`）、
  **status**（`processing`/`ready`/`failed`，Enum + 显式 CHECK 双约束）、
  **index_progress / chunk_count / index_error / source_filename**（W10 后半轮
  异步索引进度与结果，迁移 `c4f1a7e93d28`，batch 模式兼容 SQLite/PostgreSQL）、created_at
- `conversations`：id、title、user_id（→ users.id，CASCADE）、created_at
- `messages`：id、conversation_id（CASCADE）、role、content、prompt_tokens、completion_tokens、created_at
- 关系库之外还有两套独立存储：Chroma 向量库（`./chroma_db`）与 BM25 语料
  （`./data/bm25_corpus.json`）。**删文档必须三处都清，没有跨库事务**——DELETE 路由里先清索引再删关系行。
- W11 预备的 `document_chunks`（**仅 PostgreSQL，未在 SQLite 建表**）：doc_id /
  owner_id / chunk_idx / text / section / section_path / char_start /
  `embedding vector(512)` + HNSW 余弦索引。DDL 见
  `scripts/week11_pgvector_schema.sql`；**不进 Alembic 链**，因为测试库是 SQLite、
  `create_all` 不认识 `vector` 类型。

## 接口一览（前缀统一 `/api/v1`）

### 基础与认证（W1–W4）

| 方法 | 路径 | 说明 | 状态码 |
|---|---|---|---|
| GET | `/health` | 健康检查 | 200 |
| POST | `/echo`、GET `/hello` | 参数校验 / 依赖注入演练 | 200 / 422 |
| POST | `/auth/register` | 注册（邮箱密码，慢哈希存库） | 201 / 409 / 422 |
| POST | `/auth/login` | 登录返回 JWT（邮箱不存在/密码错统一 401 防枚举） | 200 / 401 |
| GET | `/auth/me` | 当前登录用户 | 200 / 401 |
| GET | `/documents` | 我的文档分页（`Page[DocumentOut]`，响应含 status / index_progress） | 200 / 401 |
| POST | `/documents` | 粘贴正文建文档并**同步建索引**（W4 契约保留，owner 取自 token） | 201 / 401 |
| POST | `/documents/upload` | multipart 文件（md/txt/pdf/docx ≤10 MB）→ **202** 占位行 → 后台异步索引 | 202 / 413 / 415 |
| GET | `/documents/{id}/status` | 轮询进度：`terminal` 收敛、`poll_after_ms` 建议间隔，不返回正文 | 200 / 404 |
| POST | `/documents/{id}/reindex` | 索引失败后重新排队；正文为空回 400 `document_empty` | 202 / 400 / 404 |
| GET/PATCH/DELETE | `/documents/{id}` | 属主内 CRUD；PATCH 改正文会 reindex，DELETE 清索引；越权统一 **404** | 200/204/404 |
| GET | `/admin/users` | 全部用户 + 文档数，仅 admin | 200 / 403 |

### LLM 对话（W5，全部需登录）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/chat` | 单轮对话，返回 answer/finish_reason/usage/估算 token |
| POST | `/chat/stream` | 单轮 SSE：`data:{delta}` 逐帧 + `[DONE]`，错误只能进 `event:error`（头已 200 不能改 500） |
| POST | `/chat/tags` | 结构化输出 `DocumentTags`（summary/tags/category） |
| POST/GET | `/conversations` | 新建 / 分页列出我的会话 |
| GET | `/conversations/{id}/messages` | 某会话全部消息（他人会话 404） |
| POST | `/conversations/{id}/messages` | 多轮对话（历史全量拼接，落库 user+assistant+usage） |
| POST | `/conversations/{id}/stream` | 多轮 SSE（独立短事务，避免流式期间占住写事务） |

### SSE 流式图问答（W10，全部需登录）

| 方法 | 路径 | 请求 | 响应 |
|---|---|---|---|
| POST | `/graph/chat/stream` | 同 `/graph/chat` | `text/event-stream`，事件序列见下 |
| POST | `/graph/resume/stream` | 同 `/graph/resume` | 同一套事件协议；无待审批点 400 |

事件协议（`app/services/sse.py` ↔ 前端 `src/api/sseProtocol.js`）：
`meta{thread_id,model,resumed}` → 若干 `token{delta}` / `tool{node,status,iteration}` /
`sources{sources[]}` / `interrupt{type,title,action,thread_id}` / `error{code,message}`
→ `done{finish_reason,usage,iterations,steps}`。每帧 `event: X\ndata: {单行 JSON}\n\n`。

三条硬约束：**响应头发出后不能改状态码**，流中错误一律 `event: error`；
`X-Accel-Buffering: no` 关代理缓冲；前端点「停止」时后端 `request.is_disconnected()`
取消上游模型调用，而不是只停浏览器读取。详见 [`WEEK10-NOTES`](WEEK10-NOTES.md)。

LLM 错误统一信封：`llm_unauthorized(401)` / `llm_rate_limited(429)` /
`llm_bad_request(400，不重试)` / `llm_unavailable(504)` / `llm_upstream_error(502)` /
`llm_invalid_output(422)`。

### RAG 问答（W6/W7，需登录）

| 方法 | 路径 | 请求 | 响应 |
|---|---|---|---|
| POST | `/rag/ask` | `question`（≤2000 字）+ 可选 `history`（≤6 条，供追问改写） | `answer` + `sources[]` + `hit_count` |

`sources[]` 每条含 `index`（与答案里的 `[n]` 行内引用对齐）、`doc_id`、`title`、
`chunk_idx`、`snippet`，以及可选的 `section` / `section_path` / `char_start`（结构化切块溯源），
和检索过程分 `distance`（余弦距离，越小越像）/ `keyword_score`（BM25，越大越像）/
`rrf_score`（融合分）。**三个分数都可能为 `null`**（纯 BM25 命中就没有 distance），
前端必须判空后才 `.toFixed()`——W7 修过一个真实白屏 bug。

`hit_count=0` 时两路检索皆空，后端**直接拒答、根本不调模型**（省钱且杜绝硬编）。
属主隔离在检索层强制：向量查询的 `where={"owner_id": ...}` 是 Protocol 签名上的必填参数，
BM25 语料也按 owner 分库，不是「查完再过滤」。

### 错误信封

业务错误 `{"error":{"code","message"}}`；参数校验失败 422 收敛成
`validation_error` + 字段 `details`；未预期异常 500 统一 `internal_error`（只记日志，不泄漏堆栈）。

## RAG 检索管线（W6 → W7）

```
文档：切块(父子块) → embedding → Chroma + BM25 语料   [POST/PATCH /documents 时同步执行]
提问：history → query rewrite → 问题 embedding
      → 向量召回 + BM25 召回 → 相关性过滤 → RRF 融合
      → 两路共识门控 → (可选) cross-encoder rerank
      → 去重到父节 → 上下文预算 → 拼 prompt(低温 0.1) → LLM
```

几个「为什么」值得记住（细节在 W6/W7 笔记）：

- **共识门控不用固定分数阈值**：BM25 绝对分随语料规模漂移（同一个错误码 token，1 篇文档 ~2.8 分、
  10 篇 ~4.9 分），而无答案噪声也能碰巧拿 2.9 分，真命中与噪声在小库里区间重叠。
  改成数「证据来源」：两路都召回 → 保留；零共识时只留 BM25 强命中（≥3.0）；都没有 → 空、拒答。
- **父子块（small-to-big）**：短子块进索引做精准命中，命中后取整节父文本喂 LLM；
  同一节多块命中只占一个上下文位。
- **rerank 默认关**：双塔召回快而浅、cross-encoder 准而慢（约 2.2GB 模型），只对门控后少量候选跑；
  小 eval 集 Recall 已到 1.0，开关由数字决定何时开（`APP_RERANK_ENABLED=false`）。
- **换 embedding 模型必须全量 reindex**：向量空间不同，新旧向量不能共库检索；
  W11 迁 pgvector 时用 W7 的 eval 集做回归。
- **文件上传已改 BackgroundTasks 真异步**（W10 后半轮）：202 立刻返回，解析 /
  切块 / embedding 在独立短事务里跑，进度写 `index_progress`，失败写 `index_error`
  并置 `failed`；`POST /documents`（粘贴正文）保留 W4 的同步索引契约，两者并存。
  W12 换 ARQ 做可重试、可跨进程的队列。

评估基线（`scripts/eval_rag.py`，17 条黄金问答，纯检索、不调 LLM、秒级零成本）：

| 配置 | Recall@4（独立 12 题） | MRR | 无答案空召回 |
|---|---|---|---|
| vector（W6 基线，加距离门槛） | 1.000 | 1.000 | — |
| hybrid（+BM25/RRF/共识门控） | 1.000 | 1.000 | 3/3 干净拒答 |
| hybrid + rerank | 1.000 | 1.000 | 3/3 |

小语料上向量基线已满分，混合检索的数字没有提升空间——它的价值是**编号类问题有双路证据**
和为更大更脏的真实语料买保险。别用满分自欺，eval 集要随线上坏 case 持续扩充（W11 闭环）。
追问改写单独评估：固定阈值下 Recall@4 从 0/2 → **2/2**（`scripts/eval_followup.py`，真实 LLM 对照）。

## 快速开始

```bash
cd knowledge-copilot
export UV_CACHE_DIR="$PWD/.uv-cache"        # 避开 ~/.cache/uv 的权限坑

uv sync
cp .env.example .env                        # 按需改 APP_DATABASE_URL / APP_SECRET_KEY / APP_LLM_API_KEY
docker compose up -d db                     # 本地 Postgres：宿主 5432 → 容器 5432
uv run alembic upgrade head                 # 建表（4 个迁移；pgvector DDL 另见 week11_*.sql，不在此链）
uv run uvicorn app.main:app --reload --port 8001
#   Swagger：http://127.0.0.1:8001/docs（前端 Vite 代理默认指向 8001）
```

端口以 `compose.yml` 与 `.env` 的 `APP_DATABASE_URL` 为准（当前都是 5432）；若 5432 被占用，
**两处要一起改**。真实 LLM 调用需在 `.env` 填 `APP_LLM_API_KEY`，否则 chat/rag 接口返回 401。

本地模型第一次运行会下载权重，国内网络建议：

```bash
export HF_HOME="$PWD/.hf-cache" HF_ENDPOINT=https://hf-mirror.com   # 沙箱里默认缓存目录不可写
# 可选开关：APP_RERANK_ENABLED=true（先跑 eval 确认收益再开，模型约 2.2GB）
```

试一下（登录拿 token 后建文档 → 提问）：

```bash
curl -X POST localhost:8001/api/v1/auth/register -H 'Content-Type: application/json' \
  -d '{"email":"a@x.com","password":"pw123456","name":"A"}'
TOKEN=$(curl -s -X POST localhost:8001/api/v1/auth/login -H 'Content-Type: application/json' \
  -d '{"email":"a@x.com","password":"pw123456"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')
curl -X POST localhost:8001/api/v1/documents -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"title":"员工手册","content":"# 年假\n每年 12 天年假。"}'
curl -X POST localhost:8001/api/v1/rag/ask -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"question":"年假几天"}'
```

## 实验与评估脚本

```bash
# 只用临时 SQLite，不需要 Docker / 真实 LLM
PYTHONPATH=. uv run python scripts/nplus1_demo.py         # N+1 对照：懒加载 1+N / selectinload 2 / 聚合 1
BASE_URL=http://127.0.0.1:8001/api/v1 bash scripts/security_check.sh   # 真实 HTTP 越权 / RBAC 实验
PYTHONPATH=. uv run python scripts/llm_experiments.py all # W5 真实 LLM：usage 算钱 / 错误 / temperature / token
PYTHONPATH=. uv run python scripts/week6_embedding_demo.py              # W6 句向量几何直觉
PYTHONPATH=. uv run python scripts/week6_rag_experiment.py              # W6 裸 LLM vs RAG + 跨租户隔离

# W7：纯检索评估（零 LLM 成本）与追问改写真实 LLM 对照
PYTHONPATH=. uv run python scripts/eval_rag.py            # 三档配置，结果写 evals/last_retrieval_metrics.json
PYTHONPATH=. uv run python scripts/eval_followup.py       # 改写前 vs 改写后 Recall@4

# W9：MCP 工具往返（内存 Client + stdio 子进程，离线零 LLM 成本）
PYTHONPATH=. uv run python -m scripts.week9_mcp_demo
```

> 真实 API key / 真实 LLM 实验需本人在场确认；自动化测试一律用 `tests/fakes.py` 的假实现，不花真实费用。

## 数据库迁移（Alembic）

```bash
uv run alembic revision --autogenerate -m "描述"   # 生成后务必人工通读
uv run alembic upgrade head                        # 升级
uv run alembic downgrade -1                        # 回滚上一版
uv run alembic current                             # 当前版本
```

W6 加 `documents.status` 时踩过：SQLite 不支持在线加约束，迁移要用
`batch_alter_table`；且 `Enum(native_enum=False)` 在 SQLite 不生成 CHECK，
模型里另写了显式 `CheckConstraint`，两边都不依赖方言行为。

## 质量检查

```bash
export UV_CACHE_DIR="$PWD/.uv-cache"
uv run ruff check .          # lint（line-length=100）
uv run ruff format .         # 格式化
uv run pytest                # 251 个测试，临时 SQLite + 依赖覆盖，假 LLM / 假向量库 / 假工具客户端
uv run python -m scripts.eval_rag --check-baseline   # 检索层指标门禁（真实 bge，零 LLM 费用）
```

沙箱环境下 pytest 默认临时目录可能误报 `FileExistsError`，可指定
`uv run pytest --basetemp="$PWD/.pytest-tmp/verify"`（该目录已被 .gitignore 忽略；
`ci-local.sh` 用带 PID 的唯一 basetemp，不需要 `rm -rf` 清场）。

**CI**：`.github/workflows/ci.yml` 三个 job —— PR / push 跑后端 ruff + pytest、
前端 `check:sse` + build；真实 embedding 的检索 eval 在 push main / 每夜 /
手动触发时跑，带 HuggingFace 缓存与基线门禁。本地想一次跑齐（含 eval）用
`bash scripts/ci-local.sh`，口径与 CI 完全一致。全程不需要任何 API key。

## 已完成清单

### 第 1 周 · Python + FastAPI 起步
- [x] `/health`、热重载、`/docs`；`POST /echo` + 非法 JSON 自动 422；`Depends` 注入 request_id
- [x] pydantic-settings 读 `.env`；统一错误信封；ruff + pytest

### 第 2 周 · HTTP/REST 与分层
- [x] notes REST 五接口（200/201/204/404/409/422）；分页 `skip/limit/total`；PATCH 局部更新
- [x] route → service 分层；请求日志中间件；CORS

### 第 3 周 · 关系数据库与 SQL（纯 SQL，不接 ORM）
- [x] 练习在 [`sql/week3/`](./sql/week3/README.md)：约束/级联、JOIN/聚合、索引 EXPLAIN、事务；SQLite + Postgres 双跑通

### 第 4 周 · ORM 与认证授权
- [x] SQLAlchemy 2 async：`get_db` 事务依赖；User/Document 模型，外键 CASCADE 实测
- [x] Alembic 迁移 upgrade/downgrade 闭环；N+1 三方案对照（6/2/1 条 SQL）
- [x] 慢哈希 + JWT；登录失败统一 401 防枚举；RBAC（admin）
- [x] 防 IDOR：owner 只取自 token，越权统一 404；测试 25 个 + HTTP 越权脚本 8/8

### 第 5 周 · 第一次调用大模型
- [x] `AsyncOpenAI` 服务层集中封装（timeout=30），裸调理解原理（不上 LangGraph）
- [x] `/chat` 单轮 + `/conversations` 多轮（历史全量拼接，证明模型无状态）；两表 + 迁移
- [x] SSE 流式（单轮/多轮）：delta 帧 + `[DONE]`，错误只能 `event:error`
- [x] `/chat/tags` 结构化输出：beta.parse 优先、降级 JSON mode + Pydantic 校验、失败回灌重试
- [x] 错误分类 + 有限指数退避重试（只重试 429/5xx/超时）；usage 落库；tiktoken 估算
- [x] 测试 49 个（全部 FakeLLM，不打真实网络）

### 第 6 周 · Embedding 与最小 RAG
- [x] 本地 `bge-small-zh-v1.5`（512 维）+ Chroma 持久化；`to_thread` 避免同步 CPU 推理堵事件循环
- [x] 字符滑窗切块（500/50）、ingest 幂等 reindex；`POST /rag/ask` 返回 answer + sources + hit_count
- [x] `documents.status` 状态机（Enum + CHECK）+ Alembic 迁移（batch 模式双库验证）
- [x] `app/models.py` 拆成 `app/models/` 包；向量检索 `where owner_id` 强制属主隔离
- [x] 抗幻觉 prompt 三件套；命中 0 块直接拒答不调模型；裸 LLM vs RAG 真实对照实验
- [x] 测试 71 个

### 第 7 周 · RAG 工程化与评估
- [x] 结构化父子分块（`#`/`##` 切节）、doc_loader（md/txt/PDF/docx，为 W10 上传铺路）
- [x] BM25（rank-bm25 + jieba）+ 向量双路召回 → RRF 融合 → **两路共识门控** → 干净拒答
- [x] cross-encoder rerank（惰性加载、开关默认关）、追问 query rewrite（失败静默回退）、上下文预算
- [x] 17 条黄金问答 eval 集 + `scripts/eval_rag.py` / `eval_followup.py`；Recall@4 / MRR 基线
- [x] sources 带 section/char_start/distance/keyword_score/rrf_score；前端修复 `null.toFixed` 白屏
- [x] 前端工程 TS → JavaScript/JSX 改写；**134 个测试全过**，ruff 干净

## 第 8 周 · 工具 Agent（Function Calling）

| 方法 | 路径 | 请求 | 响应 |
|---|---|---|---|
| POST | `/agent/chat` | `message` + 可选 `history`(≤20) + `max_iterations`(1~10) | `answer` + `steps[]` + `iterations` + token 用量 + `truncated` |

本周交付（踩坑与「为什么」见 [`WEEK8-NOTES`](WEEK8-NOTES.md)）：

- [x] 裸 SDK 手写完整工具循环：tool_calls → 校验 → 执行 → `role=tool` 回灌 → 再决策，支持多工具串联
- [x] 5 个工具：`calculator`（AST 白名单求值，不用 eval）、`get_weather`（确定性模拟）、
  `list_my_documents` / `get_document`（沿用 crud 属主隔离）、
  `search_knowledge_base`（复用 W7 混合检索，只检索不生成）
- [x] 零信任：白名单 + Pydantic 校验；坏 JSON / 错参数 / 未知工具 / 工具异常一律结构化回灌，不抛 500
- [x] 身份服务端注入（`ToolContext`），系统提示标注检索片段为不可信数据；注入实验无法越权
- [x] `MAX_ITERATIONS=6` 熔断；最小对话滑窗按「轮次组」裁剪，不拆散 tool_calls 与回执
- [x] 前端 `features/tools/` 工具过程卡片；**150 个测试全过**（W7 134 + 本周 16），ruff 干净

新增模块：`services/tools.py`（说明书 / 白名单 / 执行）、`services/tool_client.py`
（裸 AsyncOpenAI + tools 参数）、`services/tool_loop.py`（循环 + 滑窗）、
`api/routes/agent.py`。W5 的 `LLMClient` 与 134 个旧测试一行未改——新开一个 Protocol
+ 新依赖，靠 `dependency_overrides` 换假件。

> 本周逻辑全部用 `FakeToolCallingLLM` 跑通；2026-11-27 已补真实 LLM 冒烟
> （火山 Coding Plan / `deepseek-v4.1-flash`，4 个用例全过，见 `WEEK8-NOTES` 第六节）。
> 真实 Function Calling 冒烟留到下次在场时补。

### 第 9 周 · 图编排 Agent（LangGraph 1.x）

| 方法 | 路径 | 请求 | 响应 |
|---|---|---|---|
| POST | `/graph/chat` | `message` + 可选 `thread_id` / `prefetch` / `max_rounds`(1~10) | `thread_id` + `status`(done/interrupted) + `answer` + `steps[]` + `interrupt` + `iterations` |
| POST | `/graph/resume` | `thread_id` + `decision`(approved/denied) | 同 `GraphChatOut`；无待审批点 400 `no_pending_interrupt` |
| GET | `/graph/state/{thread_id}` | Bearer | `{thread_id, next[], iterations, messages, pending_action}` |

本周交付（踩坑与「为什么」见 [`WEEK9-NOTES`](WEEK9-NOTES.md)）：

- [x] `StateGraph` 显式节点 `retrieve → agent ⇄ tools → confirm`，`add_messages` / `operator.add` reducer
- [x] `AsyncSqliteSaver` checkpoint 跨请求、跨 saver 实例恢复（lifespan 进程级单例）
- [x] `interrupt` 人机审批：写操作放在暂停之后，身份只取 `ToolContext`；`thread_id` 按用户隔离且幂等
- [x] MCP 必修：FastMCP 工具服务 + langchain-mcp-adapters 消费，`owner_id` 由环境变量注入
- [x] 前端 `features/graph/` 节点时间线 / 审批卡片 / 快照；**173 个测试全过**（150 + 23），ruff 干净

新增模块：`services/graph_state.py`、`services/graph_agent.py`、`services/mcp_kb.py`、
`api/routes/graph.py`、`scripts/week9_mcp_server.py` / `week9_mcp_demo.py`。
checkpoint 落 `./.checkpoints/graph.db`（已 gitignore）；W8 的 `LLMClient` / `ToolCallingLLM`
与 150 个旧测试一行未改，图只换编排、不换工具执行与安全边界。

## 第 10 周 · SSE 流式图问答 + 异步文档上传（主体完成）

前半轮交付（三条真机记录见 [`WEEK10-NOTES`](WEEK10-NOTES.md)）：

- [x] `services/sse.py` 定义 7 类事件帧；`routes/stream.py` 两个流式端点 + 防代理缓冲响应头
- [x] `services/tool_stream.py` 流式工具客户端：`tool_calls.arguments` 分片按 `index` 累积、
  `include_usage` 收尾；`GraphService.stream()` 用 `get_stream_writer()` + `astream`
  把节点过程转成事件流，`ainvoke` 路径零改动
- [x] 前端 `api/sseProtocol.js`（纯解析）/ `sse.js`（IO）/ `stream.js`、`features/stream/`
  打字机 / 停止生成 / 工具时间线 / interrupt 卡片 / 引用角标 / 失败重试
- [x] `npm run check:sse` 固化半包回归（11 种切块大小 + 半包补齐 + CRLF 等 13 组）

后半轮交付：

- [x] **BackgroundTasks 真异步 ingest**：新增 `POST /documents/upload`（multipart，
  md/txt/PDF/docx ≤10 MB）→ 202 `DocumentAcceptedOut`；`GET /documents/{id}/status`
  轮询 `index_progress` / `terminal`；`POST /documents/{id}/reindex` 失败重试。
  `doc_loader` 解析与 embedding 都走 `to_thread`，不堵事件循环
- [x] 新迁移 `c4f1a7e93d28` 加 `index_progress` / `chunk_count` / `index_error` /
  `source_filename`；`DocumentOut` 只增不减，W4 的 201 同步索引契约原样保留
- [x] 前端文档页：拖拽 / 点击多选、XHR 上传进度、三态 badge + 进度条、
  processing 行合并轮询、terminal 收敛、失败重建索引、卸载清 timer
- [x] **修 W5 遗留债**：流式失败 / 断连由生成器 `finally` 删除悬挂的 user 消息；
  正常结束消费 `include_usage` 真实 usage 落库（拿不到才回退 tiktoken 估算）
- [x] **206 个测试全过**（194 + 12），ruff 干净，`check:sse` 13 组、
  vite build 65 模块 / 239.49 KB（gzip 75.48 KB）

## 第 11 周 · pgvector 骨架（已交付，真库验证留 W12）

按拍板，W11 的 pgvector 只做「开关 + 新实现」，**不接真实 PostgreSQL、不跑召回 A/B**——
真库要等 W12 换 `pgvector/pgvector:pg18` 镜像才有。

- [x] `settings.vector_backend`（`chroma` / `pgvector`，**默认 chroma**）+ 维度 / 表名配置；
  `get_vector_store()` 按开关挑实现，`rag_service` / `ingest_service` 一行未改
- [x] `services/pgvector_store.py`：满足现有 `VectorStore` Protocol；属主隔离写死在
  `WHERE owner_id`、`<=>` 余弦距离 + `ORDER BY distance`、先删后插幂等重灌、
  写入前校验维度 / NaN。**同步 `SqlExecutor` 可注入**，SQL 语义全部离线可测
- [x] `scripts/week11_pgvector_schema.sql`（扩展 / 表 / HNSW 索引）与
  `week11_pgvector_migrate.py`（`--dry-run` 统计、`apply_migration` 搬迁），
  两者只面向 PG、不进 Alembic / SQLite 测试链
- [x] 11 个离线单测（SQL 生成 / 属主过滤 / 结果映射 / 开关不静默回退 / 搬迁脚本）；
  当时 **217 passed**；W11 三组交付后 **237 passed**，W12 接 Langfuse 后
  **251 passed**，ruff 干净，前端 `check:sse` 13 组与 build 65 模块照常通过

开关语义：切到 `pgvector` 但尚未接真库执行器时**明确报错**，绝不静默回退 Chroma
（静默回退会让 W12 误以为迁移已生效，课程 §3.5「静默降级」坑）。

**W12 四步已全部完成**（2026-11-30，细节见 [`WEEK12-NOTES`](WEEK12-NOTES.md) 第六节）：
① compose 换 `pgvector/pgvector:pg18`（拉不动时 compose 注释里有基于本地
postgres:18 + apt 的兜底构建法）；② 执行 schema.sql（不进 Alembic 链）；
③ `app/services/pg_executor.py` 用 SQLAlchemy 同步引擎 + psycopg3 实现
`SqlExecutor`（连接池/pre_ping，:name SQL 零改动；`to_thread` 全链路化仍记为债）；
④ `--apply` 搬迁 Chroma 5 篇/12 块并跑 `scripts/week12_pgvector_ab.py`：
真库与内存精确基线 Recall@4/MRR 均 1.0 持平、逐题 top4 一致、距离差 <2e-7。

**仍需规模化验证的点**：全局 HNSW 索引叠加 `WHERE owner_id` 过滤在小库零漏召回，
但「先按索引取候选、再按 owner 过滤」在万级文档/多租户下可能漏召回；
届时重跑同一个 A/B 脚本拿数字，再决定按 owner 分区还是开 hnsw 迭代扫描——
**用 eval 数字决定，别拍脑袋**。切换：`APP_VECTOR_BACKEND=pgvector`
（前置三步见 `.env.example`），默认仍是 chroma。

## 第 11 周 · eval 进 CI（已交付）

- [x] `.github/workflows/ci.yml` 三个 job：PR / push 跑后端 ruff + pytest、
  前端 `check:sse` + build；`retrieval-eval` 在 push main / 每夜 / 手动触发，
  用真实 bge-small 跑检索层 Recall@4 / MRR 与无答案型空召回，
  uv / npm / HuggingFace 三层缓存
- [x] 决策：**PR 不跑真实 embedding**（首次要下模型与 torch，HF 网络抖动不该
  阻塞合并；离线检索链路由 pytest 覆盖），真实 eval 合入 main 后与每天夜间跑
- [x] `scripts/eval_rag.py` 新增 `--check-baseline` / `--update-baseline` /
  `--tolerance` / `--no-report`；基线 `evals/baseline_retrieval_metrics.json`
  由本地真实 eval 生成（17 题，vector 与 hybrid 的 Recall@4 / MRR 均 1.0，
  3 条无答案题全空召回），掉分超 0.02 或出现噪声召回即 **exit 1**；
  报告按日期存 `evals/reports/`（已 gitignore）
- [x] 10 个门禁纯函数单测（占位行跳过 / 缺配置算违规 / 容差边界）；
  `scripts/ci-local.sh` 本地一键复现，口径与 CI 一致
- 全程零 LLM 调用、零 API key，CI 不持有任何密钥

## 第 11 周 · 可插拔 tracing（已交付，W12 已接云）

- [x] 决策：W11 先做接口，`Tracer` Protocol 只有 `start` / `finish`；W12 新增
  `LangfuseTracer` 并在 `configure_tracer()` 注册，业务埋点一行未改
- [x] `app/observability/tracing.py`：`noop`（默认，零存储零上报）、`memory`
  （本地/测试可 `export()`）与 W12 的 `langfuse` 三个后端；`span()` / `traced()`
  装饰器、ContextVar 请求上下文、`prompt_version` / `user_id` / `feature` 标签
- [x] 埋点：`http.request`（中间件根 + X-Request-Id 与响应体统一）、
  `rag.answer` / `rag.hybrid_recall`、`llm.chat` / `llm.stream_chat`
  （含 TTFT 与真实 usage）、`agent.tool_loop` / `tool.<name>`；
  异常标 error 且保证 span 收尾，断连取消不吞（W10 的 `CancelledError` 教训）
- [x] **脱敏边界**：`sanitize` 丢弃 prompt / 文档片段 / 工具参数 / 输出原文 /
  密钥类键名，超长字符串换成长度，非标量换类型名；异常只记类型不记 message
- [x] 选 `langfuse` 但缺凭据 / 缺 SDK 时**明确报错**，绝不静默降级；
  11 个离线测试覆盖父子层级、脱敏、异常、装饰器与真 HTTP 根 span
- [x] W12 已补：`LangfuseTracer` + 云免费档接入（key 只进环境变量）、
  13 个离线单测、本地 OTLP 端到端冒烟（见下一节）
- [ ] W12 后半：`llm_usage` 表与 `/usage/summary`、成本看板、按 feature 聚合

## 第 12 周 · Langfuse 云接入（已交付，真云冒烟待 key）

- [x] `langfuse 5.x`（OTel 原生）进依赖；`app/observability/langfuse_tracer.py`
  实现 W11 的 `Tracer` Protocol，业务埋点一行未改
- [x] **映射**：`http.request` / `rag.answer` → span、`rag.hybrid_recall` →
  retriever、`llm.*` → generation、`tool.*` → tool、`agent.*` → agent；
  `prompt_tokens` / `completion_tokens` → `usage_details`，`prompt_version` →
  version，异常 → `level=ERROR` + 异常类型名
- [x] **trace 对齐**：任意 `X-Request-Id` 经 sha256 映射成 W3C 32-hex trace id；
  子 span 用「父 observation 的 SDK id」作 parent，云端父子树与本地一致；
  原始 request id 与云端 id 都进 metadata，便于按报障 id 反查
- [x] **脱敏**：只上报已 `sanitize()` 的标量；events 只报名称不带参数；异常只报
  类型不报 message；prompt / 文档片段 / 工具参数 / 输出原文一律不外传
- [x] **修 W11 脱敏误杀**：原 `sanitize()` 按 `"token"` 子串拦截，把
  `prompt_tokens` / `completion_tokens` 一起丢掉，usage 从未真正进过 span；
  改成整数白名单放行、字符串仍拦截，云端成本面板才有真实数字
- [x] **观测不能拖垮业务**：SDK 的 start / update / end 异常都告警并跳过上报，
  span 照常收尾；但「配了 langfuse 却缺凭据 / 缺 SDK」在启动期 fail fast
- [x] `main.py` lifespan 退出时 `shutdown_tracer()` 冲刷缓冲，避免末尾 trace 丢失
- [x] 本地端到端：`scripts/week12_langfuse_smoke.py --local` 起 mock OTLP 端点，
  解码真实 SDK 的 gzip OTLP 包，断言 3 条 span / trace 一致 / 父子链接 /
  generation usage / 脱敏共 7 项，exit 0，**不需要云账号**

启用（凭据只进环境变量或本机 `.env`，绝不进 git / CI）：

```bash
export APP_TRACING_BACKEND=langfuse
export APP_LANGFUSE_PUBLIC_KEY=pk-lf-...   # 云控制台 Settings → API Keys
export APP_LANGFUSE_SECRET_KEY=sk-lf-...
# export APP_LANGFUSE_HOST=https://cloud.langfuse.com  # EU 默认，US 换 us.cloud...
uv run python -m scripts.week12_langfuse_smoke --auth-check   # 真云冒烟
```

`--local` 不需要任何 key；云模式可选 `--auth-check` 先验凭据。冒烟打一条
3 span 的 trace，打印 `X-Request-Id` 与 32-hex `trace_id`，到控制台 Traces 搜索即可。
真云首次连通验证需本人在场提供 key（本轮未拿到，故只做了本地端到端）。

## 下一步与已登记的债

**W10 只剩**：真实 LLM 的流式冒烟（需 key 且本人在场；本轮全部离线假件，零费用）。

**W11 已交付三组**，**W12 已接 Langfuse 云**（本地 OTLP 端到端验证通过，
真云冒烟待 key）。下一组待排：用量表 / 成本看板、韧性（分层超时 / 熔断 /
限流 / 降级）、OWASP 自查与注入对抗、prompt 集中与版本化、MCP 接真实混合检索；
pgvector 真库 A/B 仍随 W12。

| 债务 | 排期 | 说明 |
|---|---|---|
| 多工具并发执行 | W12 | 图节点仍串行；拆独立只读 session 后再用 gather |
| ~~有副作用工具的人机确认（`interrupt`）~~ | ~~W9~~ | ✅ 已由 confirm 节点 + checkpoint 落地 |
| MCP 接真实 W7 混合检索（当前为演示语料） | W11 | 独立进程需自建只读连接或走只读 HTTP |
| ~~ingest 同步执行、大文档一直 processing~~ | ~~W10 后半~~ | ✅ 已改 BackgroundTasks 真异步闭环；W12 换 ARQ 做可重试队列 |
| ~~文档上传 + 状态轮询 UI~~ | ~~W10 后半~~ | ✅ 拖拽上传 + 进度 + 三态轮询已落地 |
| ~~流式失败悬挂消息落库、消费 `include_usage`~~ | ~~W10 后半~~ | ✅ 断连/失败清悬挂 user 消息；真实 usage 落库 |
| ~~真实 LLM 流式冒烟~~ | ~~W10 收尾~~ | ✅ 2026-11-30 DeepSeek 真 key 三层验证；抓修 confirm 节点 resume 缺 token 帧 |
| ~~react-markdown 富文本~~ | ~~W10 选做~~ | ✅ 前端 `components/Markdown.jsx` + `check:markdown` 安全回归；代码块高亮、多会话草稿仍选做 |
| ~~Chroma → pgvector 骨架（开关 + 实现 + DDL/搬迁脚本）~~ | ~~W11~~ | ✅ 已落地，11 个离线单测；真库 A/B 回归留 W12 |
| ~~pgvector 真库接入 + W7 eval 召回 A/B 回归~~ | ~~W12~~ | ✅ 四步完成（2026-11-30）：pg18 镜像 + schema + psycopg3 执行器 + `--apply`；A/B Recall@4/MRR 1.0 持平，脚本 `week12_pgvector_ab.py` 可复现 |
| ~~eval 进 CI~~ | ~~W11~~ | ✅ workflow + 基线门禁；PR 跑确定性四项，合入 main / 每夜跑真实 embedding eval |
| ~~Langfuse 可插拔 tracing 接口~~ | ~~W11~~ | ✅ noop + memory 双后端，全链路埋点与脱敏；W12 已补第三个云后端 |
| ~~Langfuse 云免费档接入~~ | ~~W12~~ | ✅ `LangfuseTracer` + OTLP 上报 + 本地端到端冒烟；真云冒烟待 key |
| `llm_usage` 表 / `/usage/summary` + 成本看板 | W12 后半 | W11/W12 已备好真实 usage / TTFT 埋点，缺落库与聚合接口 |
| 分层超时 / 熔断 / 限流、OWASP 自查与注入对抗 | W11 后半 | 课程范围大，按「完成且上线 > 清单全勾」可顺延 W12 |
| PG 版本统一 18 / `pgvector:pg18`、ARQ、Docker、公网部署 | W12 | 北极星：公网可访问 + 2–3 个真人试用 |
