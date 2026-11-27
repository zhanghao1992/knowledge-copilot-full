# 第 12 周 · 异步任务、部署与上线

> 最后一周把它变成"能给别人用的服务"。你已经有后端、数据库、鉴权、RAG、Agent、流式、评估；本周补齐**运维侧**：
> 慢任务后台化、向量数据与关系数据合流、容器化、CI/CD、反向代理（尤其 SSE）、密钥管理、压测与备份。
> 你是第一次做部署，本周会把 Docker/CI 等概念从零讲清，但只讲本项目用得到的部分。
> 交付物：`docker compose up -d` 一键起全栈（API + worker + Postgres/pgvector + Redis + 前端 + 反代），CI 跑测试/eval，服务部署到公网 HTTPS，并有一份真实压测与回滚预案。

---

## 1. 本周目标

- [ ] 理解同步请求 vs 后台任务：为什么文档 embedding 不能卡在 HTTP 里
- [ ] 用 Redis + ARQ 实现 worker：任务入队、重试、状态、幂等
- [ ] （推荐）向量库从 Chroma 迁到 pgvector：一个 Postgres 同时管关系与向量，跑混合检索
- [ ] 理解 Docker 基础：镜像、容器、Dockerfile、多阶段构建、volume、compose
- [ ] 容器化 API / worker / 前端静态资源；服务依赖与健康检查
- [ ] Nginx/Caddy 反向代理：HTTPS、SSE 关键配置（关缓冲、长超时）
- [ ] CI：GitHub Actions 跑 ruff/pytest/离线 eval，构建镜像；部署时"先迁移后发布"
- [ ] 密钥与环境管理；模型 key 只在服务端、配额与轮换
- [ ] 压测：CRUD 与流式/RAG 分开压，读得懂 TTFT/P95/并发上限；据此设限流与 worker 数
- [ ] 备份 + **真实恢复演练**；上线 checklist 全过一遍

---

## 2. 概念对照（前端视角）

| 你熟悉的 | 部署/运维对应 |
|---|---|
| `npm run build` 产静态产物 | Docker build 产"镜像"：代码+运行时+依赖的不可变模板 |
| 在某个 Node 版本跑产物 | 容器从镜像启动，自带 Python/系统依赖，环境一致 |
| package manager + 本地起多个 dev 服务 | docker compose 一条命令编排 API/DB/Redis/worker 多个容器 |
| 任务丢给 Web Worker / 消息触发后台处理 | 后端任务队列：API 入队后立即返回，worker 进程异步消费 |
| 环境变量（VITE_*） | 服务端环境变量/secret：数据库密码、模型 key，不进前端包 |
| Vercel/Netlify 自动部署 | CI/CD：push 后自动测试、构建镜像、部署、失败回滚 |
| 前端性能看 LCP/INP | 后端看 P50/P95/P99、吞吐、错误率；LLM 额外看 TTFT 与 token 成本 |
| 浏览器同源/代理配置 | Nginx 是入口反向代理：TLS、域名、转发、SSE 缓冲控制 |
| localStorage/IndexedDB 持久数据 | 容器本身易失；数据库/上传文件必须放 volume 或外部存储 |

---

## 3. 核心知识（从零讲）

### 3.1 为什么慢任务必须移出 HTTP 请求

上传文档后的链路：解析 → 切块 → embedding（CPU 或外部 API）→ 写向量库，可能耗时几秒到几分钟。
如果放在 `POST /documents` 里同步做：
- HTTP 请求长时间挂起，容易超时；用户刷新就不知道状态；
- 占用 Web 进程/连接，大量上传会拖垮正常问答；
- 失败重试困难，用户可能重复提交。

正确模式（周 10 已经先返回 202，本周补真正的执行端）：
```
API 进程：收文件 → 存原文 + documents(status=processing) → 向队列投 job → 立即返回 202
Redis：  暂存 job（可靠的消息中间件）
Worker：独立进程轮询队列 → 执行 ingestion → ready / failed(+错误原因)
前端：  轮询或 SSE 看 status 变化
```

### 3.2 ARQ + Redis：最小可用任务队列

- **Redis**：内存键值数据库，也常被当作队列/缓存/锁。先把它当"可靠存待办任务的地方"。
- **ARQ**：asyncio 原生的轻量 Python 任务队列（API 与 worker 是不同进程，共用同一份代码和 Redis）。

```bash
uv add arq
```
```python
# app/tasks.py
async def ingest_document(ctx, doc_id: int) -> None:
    async with SessionLocal() as db:
        doc = await crud.get_document(db, doc_id)
        if not doc or doc.status == "ready":
            return                         # 幂等：重复投递不重复入库
        try:
            text = extract_text(doc)
            chunks = chunk_text(text)
            vectors = await asyncio.to_thread(embed_texts, chunks)   # CPU 不阻塞 worker 事件循环
            upsert_chunks(doc_id=doc.id, owner_id=doc.owner_id, chunks=chunks, vectors=vectors)
            doc.status = "ready"
            await db.commit()
        except Exception as e:
            doc.status = "failed"
            doc.error = str(e)[:500]
            await db.commit()
            raise                        # 抛出后 ARQ 按配置重试

class WorkerSettings:
    functions = [ingest_document]
    redis_settings = RedisSettings(host=settings.redis_host)
    max_jobs = 4                         # 按 embedding 方式调：本地模型受 CPU 限，API embedding 可更高
    max_tries = 3
```
API 入队：
```python
from arq import create_pool
pool = await create_pool(RedisSettings.from_dsn(settings.redis_url))
await pool.enqueue_job("ingest_document", doc.id)
```
- API 与 worker **独立扩缩**：问答是 IO 等待（可高并发），embedding 受 CPU/外部限流约束；
- **幂等是硬要求**：消息队列至少一次投递可能重复；以 `doc_id` 做 upsert 或先删旧 chunk 再写，别产生重复向量；
- 其他适合入队：批量 reindex、历史摘要、给长文档生成标签、导出。

### 3.3 pgvector：让 Postgres 同时存向量（推荐收尾）

周 6 用 Chroma 是为了零运维入门；生产常见做法是用 **pgvector 扩展**给 Postgres 加向量能力：
- 少一个有状态组件（备份/权限/事务复用 Postgres）；
- 关系字段与向量可以一起过滤/JOIN：天然 `WHERE owner_id=? AND status='ready'`；
- 全文检索 + 向量可以在一条 SQL 里做混合检索（周 7 的 RRF）。

要点：
```sql
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE document_chunks (
  id BIGSERIAL PRIMARY KEY,
  document_id BIGINT REFERENCES documents(id) ON DELETE CASCADE,
  owner_id BIGINT NOT NULL,
  chunk_index INT NOT NULL,
  content TEXT NOT NULL,
  embedding vector(512)          -- 维度必须与你的 embedding 模型严格一致
);
CREATE INDEX ON document_chunks USING hnsw (embedding vector_cosine_ops);
-- owner_id 仍建普通 B 树索引
CREATE INDEX ON document_chunks(owner_id);
```
- 距离操作符：`<=>` 余弦距离、`<->` L2、`<#>` 内积（具体以 pgvector 版本文档为准）；
- 索引：**HNSW** 通常查询快、适合高召回；IVFFlat 需要先有数据、训练 lists 参数；学习项目用 HNSW 省心；
- 迁移：Alembic 里加 `CREATE EXTENSION`，用 SQLAlchemy 的 Vector 类型或 `op.execute`；
- 从 Chroma 迁移：写一次性脚本，读取所有 chunk + metadata，批量插入 PG；维度不一致必须重新 embedding；
- 混合检索：Postgres 全文 `tsvector/plainto_tsquery`（中文要装 zhparser/jieba 或继续应用层 BM25）得关键词分，向量距离得语义分，在 SQL/应用层做周 7 的 RRF。

### 3.4 Docker：从概念到本项目镜像

最小词汇：
- **镜像（image）**：打包好的模板（操作系统精简层 + Python + 依赖 + 你的代码），有版本/摘要；
- **容器（container）**：镜像跑起来的一个隔离进程；容器可随时杀掉重建；
- **volume**：容器外的持久磁盘，数据库数据必须放 volume；
- **Dockerfile**：构建镜像的脚本；**compose.yml**：本地/单机编排多个容器如何连接。

API/worker 共用镜像、不同启动命令的多阶段构建：
```dockerfile
FROM python:3.12-slim AS builder
RUN pip install --no-cache-dir uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY . .
RUN uv sync --frozen --no-dev

FROM python:3.12-slim AS runtime
WORKDIR /app
COPY --from=builder /app /app
ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8000
# 默认启动 API；compose 里给 worker 覆盖 command
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
```
规则：
- 固定 **Python 3.12**；`uv sync --frozen` 按 lock 文件装，构建可复现；
- 先 copy 依赖清单再 copy 源码，利用 Docker 层缓存（依赖没变时不必重装）；
- 本地 embedding 模型：**打进镜像或启动前预下载到 volume**，设好 `HF_ENDPOINT`，别让生产容器启动时临时连 HuggingFace；
- 前端：`vite build` 产静态文件，可交给 Nginx 镜像托管，小项目也可 FastAPI StaticFiles（生产更推荐 Nginx/CDN）。

compose 核心结构：
```yaml
services:
  db:
    image: pgvector/pgvector:pg18   # 与本地 PG18 对齐；部署前先 docker pull 确认该 tag 可用
    environment: [POSTGRES_USER/copilot, POSTGRES_PASSWORD/copilot, POSTGRES_DB/copilot]
    volumes: ["pgdata:/var/lib/postgresql/data"]
    healthcheck: ["CMD-SHELL", "pg_isready -U copilot"]
  redis:
    image: redis:7
    healthcheck: ["CMD", "redis-cli", "ping"]
  api:
    build: .
    env_file: .env
    depends_on: { db: {condition: service_healthy}, redis: {condition: service_healthy} }
    command: uvicorn app.main:app --host 0.0.0.0 --port 8000
  worker:
    build: .
    env_file: .env
    depends_on: { db: {condition: service_healthy}, redis: {condition: service_healthy} }
    command: arq app.tasks.WorkerSettings
  proxy:
    image: caddy:2        # 或 nginx；挂载 Caddyfile，自动 HTTPS
    ports: ["80:80", "443:443"]
volumes: { pgdata: {} }
```
注意：`depends_on + healthcheck` 只保证启动顺序；应用仍要有连接重试（`pool_pre_ping`）。

### 3.5 迁移怎么在部署时执行

**不要让每个 API 副本启动时自动 `alembic upgrade head`**——多副本同时启动会并发跑迁移，可能互相冲突。
推荐：
1. CI 构建镜像；
2. 部署前先备份数据库；
3. 跑一个**一次性迁移任务**（`docker compose run --rm api alembic upgrade head`）；
4. 迁移成功后再滚动重启 api/worker；
5. 健康检查通过后切流量；失败则用备份 + `downgrade`/修复镜像回滚。

### 3.6 反向代理与 SSE（本周最容易踩的坑）

代理负责：域名、TLS 证书、把 `/api` 转给 API、静态资源、压缩、安全头。SSE 必须特殊配置，否则会被"缓冲"。

Nginx：
```nginx
location /api/ {
    proxy_pass http://api:8000;
    proxy_http_version 1.1;
    proxy_set_header Connection "";
    proxy_buffering off;          # 关键：有 token 立刻发给客户端
    proxy_cache off;
    proxy_read_timeout 3600s;     # 长回答不能被默认 60s 切断
    proxy_send_timeout 3600s;
    chunked_transfer_encoding on;
}
```
Caddy 更简单（自动 HTTPS），但也要关反代缓冲/调长超时；响应头里加 `X-Accel-Buffering: no` 可作为双保险。周 10 联调若看到"憋一会儿一次性输出"，先查这里。

### 3.7 CI/CD：从 push 到上线

GitHub Actions 最小流水线：
1. checkout、装 uv/Python 3.12、`uv sync`；
2. `ruff check`、`ruff format --check`；
3. services 起 Postgres/Redis，跑 `pytest`（测试用独立数据库）；
4. **PR 跑离线检索 eval（不调 LLM）**；nightly 跑完整 LLM judge（省钱、抗上游波动），周 11 已设规则；
5. 构建镜像并推 registry（GitHub GHCR/Docker Hub/国内镜像仓）；
6. 部署：SSH 到 VPS 拉新镜像 → 备份 → 迁移 → 滚动重启 → 健康检查。

国内服务器注意：Docker Hub 拉取慢，配置 registry mirror 或使用国内仓；基础镜像 pin 版本（最好 digest），别用模糊的 `latest`。

部署目标选择：学习首选**一台云 VPS + compose + Caddy 自动 HTTPS**（每层都看得见）；PaaS（Fly.io/Render）更省心但黑盒更多；公司有 K8s 时再学 Deployment/Service/Ingress，概念与 compose 相通。

### 3.8 配置与密钥

- 本地 `.env`（不进 git）；服务器用部署平台 secret / `docker compose` 受保护 env 文件 / 系统环境变量；
- 至少区分 dev / staging / prod：数据库、模型 key、CORS 域名、日志级别、限流阈值都不同；
- **模型 key 只在 API/worker 服务端**；前端永远只调你的后端（否则 key 从浏览器包泄露、无法限流计费）；
- key 设置用量上限/独立项目；准备备用 provider/key 支撑周 11 的降级；支持轮换；
- 日志、Langfuse、错误追踪中不打印密钥与 PII；生产不开调试错误页。

### 3.9 压测与容量（AI 接口与 CRUD 完全不同）

- CRUD：高 QPS、毫秒级，主要受 DB 连接池、索引影响；
- RAG/流式：单请求秒级，大部分时间在**等上游模型**。async 能让一个进程挂很多等待连接，但真实瓶颈常是：上游 RPM/TPM 配额、embedding/rerank 吞吐、DB 池、worker 并发、SSE 连接数。

工具：`k6`/`locust`/`wrk`；SSE 需要专门脚本统计 **TTFT（首 token）** 和总时长，而不只是请求结束时间。

要得到的结论（写进 WEEK12-NOTES）：
- 普通接口：QPS、P95、错误率、DB CPU/连接；
- RAG：不同并发下 TTFT/P95、embedding/rerank/LLM 各 span 耗时（看 Langfuse）、上游是否 429；
- worker：文档 ingestion 吞吐、队列积压增长速度；
- 据此设置限流、`max_jobs`、DB pool、副本数——**用数据设阈值，不拍脑袋**。

### 3.10 备份、恢复与监控

- Postgres（含 pgvector）：定时 `pg_dump` 或 PITR/WAL 归档；上传文件/对象存储也要备份；配置与 compose 文件进 git；
- **必须做一次真实恢复演练**：在隔离环境恢复备份、启动服务、抽查文档与向量检索；只备份不验证等于没备份；
- 监控：主机 CPU/内存/磁盘、容器存活、DB/Redis、队列长度、错误率、P95/TTFT、每日 token 成本、429/降级次数、文档失败率；
- 告警：错误率/成本飙升/队列堆积/磁盘将满/ ready 探针失败。

### 3.11 上线 Checklist（逐条勾）

- [ ] 所有接口有认证；越权（IDOR）手测：A token 访问 B 资源全 404
- [ ] 注入/恶意文档/越权工具/SSRF/XSS 安全演练通过（周 11）
- [ ] 限流、超时、重试、熔断、降级均人为触发验证
- [ ] SSE 经代理逐字输出，长回答不被 60s 切断，断连会取消上游
- [ ] Alembic 可 upgrade/downgrade；发布前已备份；迁移只执行一次
- [ ] 模型 key 不出现在前端包、日志、trace；有配额与轮换
- [ ] worker 独立重启不丢任务；ingestion 幂等；failed 可见可重试
- [ ] CI 绿：ruff/pytest/离线 eval；核心 eval 分数较基线未回退
- [ ] health/live 与 health/ready 正确；日志带 request_id
- [ ] 数据库/上传有自动备份并完成恢复演练
- [ ] 压测报告归档：CRUD 与 RAG 的瓶颈、容量、限流参数有依据
- [ ] 邀请真实用户试用，点踩/坏案例回灌 eval，进入"上线→观测→改进"循环

---

## 4. 练习清单

- [ ] 文档 ingestion 改 ARQ 真后台：API 202 返回；worker 处理；processing→ready/failed 全程可观测
- [ ] 验证幂等：同一 job 手动投两次，不产生重复 chunk；模拟 worker 中途失败的重试行为
- [ ] 迁 pgvector：开扩展、建表/索引、Alembic 迁移、从 Chroma 灌数据、语义检索与 owner 过滤通过
- [ ] 写多阶段 Dockerfile；全新环境 `docker compose up -d` 从零跑通 db/redis/api/worker/proxy
- [ ] 配置 Caddy/Nginx + HTTPS，真机验证 SSE 逐字、长回答稳定、断连取消
- [ ] GitHub Actions：ruff+pytest+离线 eval 全绿；构建镜像；写部署步骤（先迁移后发布）
- [ ] 审计前端产物与仓库：确认无模型 key、无 `.env`；给 key 配额度上限
- [ ] 用 k6/locust 分别压普通接口与 RAG/流式，输出 QPS/TTFT/P95/瓶颈报告
- [ ] 配置定时备份并做一次隔离环境恢复演练（关系数据 + 向量 + 文件）
- [ ] 完整走一遍上线 checklist；邀 2-3 人用一周，收集坏案例回 eval
- [ ] 写 `WEEK12-NOTES.md`：部署拓扑图、SSE 反代配置、压测结论、回滚步骤

---

## 5. 常见坑（规则 + 原因）

1. **在 HTTP 请求里做 embedding/解析**——上传接口超时、拖垮服务。原因：任务又慢又吃资源。入队后台处理，立即返回状态。
2. **worker 任务不幂等**——重试/重复投递产生重复文档块。原因：队列通常至少一次投递。以 doc_id upsert，先检查状态。
3. **数据写在容器可写层**——容器重建数据全丢。原因：容器文件系统是临时的。数据库/上传放 volume/对象存储。
4. **多副本启动同时跑迁移**——迁移并发冲突。原因：DDL 不是为并发执行设计的。迁移作为独立一步先于发布执行。
5. **用 latest 标签部署**——无法确定跑的是什么，回滚困难。原因：latest 会变。pin 版本/digest，镜像不可变。
6. **SSE 忘关代理缓冲**——假流式，体验倒退。原因：Nginx 默认攒响应。proxy_buffering off + 长超时。
7. **生产容器启动时临时下载模型/依赖**——网络失败导致启动随机挂。原因：生产环境不应依赖未固化外网。模型打进镜像或挂卷，依赖 lock。
8. **把 key 塞进 VITE/NEXT public 环境**——打包进浏览器。原因：前端无秘密可言。所有模型调用经你后端。
9. **只压测 CRUD 就以为 AI 接口没问题**——真实瓶颈在上游配额和长连接。原因：两者负载模型不同。分别压，测 TTFT 与 429。
10. **不限制 worker 并发调用 embedding/LLM**——打爆外部配额，自己也 429。原因：本地 async 并发不等于外部允许并发。按配额设 max_jobs 和限流。
11. **只备份不演练恢复**——真出事才发现备份坏/缺文件。原因：备份可用性未经证明。周期性在隔离环境恢复验证。
12. **发布没有回滚路径**——坏版本长时间影响用户。原因：迁移和镜像都可能出问题。备份 + 旧镜像保留 + downgrade/前向修复预案。

---

## 6. 自测题（毕业答辩）

1. 画出从"用户上传文档"到"状态 ready"的完整异步链路，说明 API、Redis、worker、数据库各自职责。
2. 为什么 worker 任务必须幂等？举一个不幂等导致的具体事故。
3. pgvector 相比独立 Chroma 的收益与代价？HNSW 索引解决什么？embedding 维度变了会怎样？
4. 解释镜像、容器、volume、compose 分别是什么；为什么数据库要挂 volume？
5. 多阶段 Dockerfile 为什么先 copy `pyproject.toml/uv.lock`？`uv sync --frozen` 的意义？
6. 生产迁移为什么不能挂在每个 API 进程启动上？正确发布顺序是什么？出问题如何回滚？
7. 写出让 SSE 在 Nginx 后正常工作的关键配置，并解释每一条的原因。
8. CI 中为什么 PR 只跑离线 eval，而完整 LLM judge 放夜间？成本与稳定性之外还有什么考量？
9. 为什么模型 key 绝不能进前端？若浏览器直连模型服务，会失去哪些服务端控制？
10. RAG/流式接口压测要看哪些指标？如果 P95 差但你本机 CPU 很闲，下一步去哪查？
11. 备份策略至少包含哪些数据？怎么证明备份真的可用？
12. 从代码合并到用户可用，描述一次完整 CI/CD 与上线验证流程。

---

## 7. 毕业之后：下一步分叉方向

你现在具备的是 **AI 应用工程师 / AI 全栈**的完整主干。之后按兴趣选：

- **更 AI/算法**：embedding/rerank 微调、信息检索、评测科学、本地推理（Ollama/vLLM/GGUF）、小模型蒸馏、Prompt/Agent 模式库。
- **更 Agent 平台**：多 Agent 协作、长时任务、MCP 工具生态、工作流引擎、Agent 可靠性与评测。
- **更数据/知识工程**：OCR/文档解析、知识图谱、结构化抽取、数据同步与治理。
- **更平台/SRE**：Kubernetes、GPU 调度、模型网关（多 provider 路由、计费、配额）、可观测与成本平台。
- **更产品**：多租户、按 token 计费、团队权限、知识库连接器，把 copilot 做成真 SaaS。

保持这 12 周最核心的工程习惯：**入口/出口都做类型校验、一切资源按属主隔离、慢 IO 异步化、安全默认最小权限、所有优化用 eval 和数据说话。**

> 回到总览：[README.md](./README.md)
