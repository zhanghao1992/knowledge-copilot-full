# 计划调整记录 · 2026-10-22（W5 完成后、W6 开工前）

> 触发：W1–W5 全部完成后，请「软件架构师」与「AI 应用工程师」两个专家角色独立审阅了
> 学习文档 + knowledge-copilot 真实代码。两份评审结论高度收敛，评分 8.5/10 与 8/10：
> **骨架保留，问题集中在容量排期、一个硬错误、若干安全/测试债务。**
> 已采纳全套调整（用户确认「采纳全套，现在开始」）。本文件记录裁决与理由，后续周文档按此执行。

---

## 一、评审发现与采纳裁决

| # | 发现 | 来源 | 严重度 | 裁决 |
|---|---|---|---|---|
| 1 | week7 写了不存在的包 `rank-bm24`（PyPI 404），正确是 `rank-bm25`（`from rank_bm25 import BM25Okapi`） | AI | P0 硬错误 | **已修**：week7 文档 3 处（:45/:63/:66） |
| 2 | W12 容量是三周的量：ARQ + pgvector 迁移 + Docker + 六服务 compose + HTTPS + CI + 压测 + 恢复演练互相阻塞 | 架构 | P0 | **拆**：pgvector 提前到 W11；ARQ 保留 W12；W12 只做"让它上线" |
| 3 | W10 假异步死局：文档要求 POST 立即返 202/processing，但执行端（ARQ）W12 才有，状态永远不会变 ready | 架构 | P0 | **改 W10**：先用 FastAPI `BackgroundTasks` 跑通"提交→后台处理→ready"完整闭环；W12 再换 ARQ |
| 4 | SQLite 测试没开 `PRAGMA foreign_keys=ON`，外键 CASCADE 从未被测试验证（SQLite 默认关外键） | 架构 | P1 | **已修**：conftest 每连接开启 + 新增级联删除测试 |
| 5 | `secret_key` 弱默认值（`dev-only-change-me`）在 prod 静默可用，可伪造任意 JWT | 架构 | P1 | **已修**：Settings 加 `@model_validator`，prod 环境弱密钥/localhost CORS 直接 fail-fast |
| 6 | 错误信封不统一：业务错误是 `{error:{code,message}}`，422 却是 FastAPI 默认 `{detail:[...]}`，裸 500 会泄漏堆栈 | 架构 | P1 | **已修**：main.py 注册 RequestValidationError（422 收敛同信封+字段 details）和 Exception 兜底（500 统一文案+日志，不泄漏） |
| 7 | W11 严重超载（观测+eval+成本+限流+注入防护+滑窗+语义缓存） | 架构 | P1 | **拆**：最小滑窗前移 W8；探针/基础日志前移部署周；W11 聚焦观测/eval 进 CI/pgvector 迁移/安全 |
| 8 | MCP（Model Context Protocol）在 2026 已是 Agent 工具接入事实标准，原计划完全没有 | AI | P0（产业时效性） | **W9 加半天必修**：FastMCP 写一个 `search_knowledge_base` 工具服务 + 用 langchain-mcp-adapters 消费 |
| 9 | pgvector 迁移时机 | 双方分歧 | P1 | **裁决放 W11**（不采纳架构师的 W7）：BM25 用 rank-bm25 内存实现仅约 30 行、学的是可迁移的 RRF 概念；W11 迁移时用 W7 建好的 eval 集做回归，A/B 验证召回不掉 |
| 10 | embedding 缓存前移 | 架构 | P2 | 接受：embedding 缓存随 W6/W7 做（省钱省时间）；"语义缓存"概念仍留 W11 |
| 11 | W6 拆 `app/models.py` 为包 + status 用 Enum/CHECK | 架构 | P1 | **纳入 W6**：随 Document.status 一起做，Enum + CHECK 双约束 |
| 12 | PG 版本三处不一致（文档 PG16 / compose.yml `postgres:18` / week12 `pgvector:16`） | 架构 | P2 | 统一为 **PostgreSQL 17**（2026 稳定主流），W12 容器化时落地 `pgvector/pgvector:pg17`；本周不动 compose |
| 13 | 流式失败悬挂消息：`chat.py` gen() except 后只发 error 事件，assistant 消息不落库；`include_usage` 未消费 | 架构 | P2 | **纳入 W10**：随 React 联调一起改（失败也落库标记 error 状态；收尾 usage 落 token 计数） |
| 14 | `crud/document.py` create 直接吃 HTTP schema（持久层渗漏） | 架构 | P2 | **纳入 W6**：随 ingest 改造时换成内部数据类/dict |
| 15 | DeepSeek 模型现状刷新：`deepseek-chat` 已路由到 deepseek-flash（V4.1，1M 上下文、thinking、前缀缓存 `prompt_cache_hit_tokens`） | AI | P2 | W5 **不重做**，NOTES 补记；thinking 半页内容放 W8 prompt 部分；W11 观测时看缓存命中 token |
| 16 | 多模态 / 更强 embedding（Qwen3-Embedding、硅基流动 bge-m3、fastembed 备选） | AI | 选做 | 不替代主线 RAG（扫描件仍需 OCR）；W7 文档给升级路径作为选做 |
| 17 | Docker 是否前移 W6 | 架构建议 | — | **不采纳**：W6 概念密度已高（embedding+向量检索+切块），uv + hf-mirror 足够本地跑；容器化留在 W12 作为部署周核心学习目标 |
| 18 | Langfuse 部署方式 | AI | P2 | W11 先用 **Langfuse 云免费档**，自托管降级为选做，避免又多一个组件拖垮上线周 |

**最高优先级原则（AI 工程师强调，采纳为全计划北极星）**：
> W12 末必须有一个**公网可访问、2–3 个真人用过**的成品。完成且上线 > 清单全勾。
> 因此每周内容分「必修 / 选做」，时间不够时砍选做保上线。

---

## 二、调整后的周次地图（W6 起）

| 周 | 主题 | 必修交付 | 相对原计划变化 |
|---|---|---|---|
| **6** | Embedding 与最小 RAG | chunking → bge-small-zh 本地 embedding → Chroma 持久化 → Document.status 迁移 → 同步 ingest → `POST /rag/ask`（sources） → 对照实验 | ＋拆 `models.py` 为包、status Enum/CHECK、修 crud 渗漏 |
| **7** | RAG 工程化 + eval | 混合检索（rank-bm25 **BM25Okapi** + 向量 RRF）、重排、引用溯源、**黄金问答 eval 集 + 命中率基线** | 修硬错误；embedding 缓存；必修/选做分层；bge-m3/Qwen3 升级选做 |
| **8** | Function Calling | 手写完整工具循环（不依赖框架） | ＋**最小对话滑窗**（从 W11 前移，解决 token 膨胀）；thinking 模式半页 |
| **9** | LangGraph 1.x Agent | 状态图、checkpoint、危险操作人机审批 | ＋**MCP 半天必修**：FastMCP 包 RAG 检索工具 + langchain-mcp-adapters 消费 |
| **10** | SSE + React 全栈联调 | 打字机/中断重连/上传/引用高亮/确认卡片 | ＋**BackgroundTasks 真异步闭环**（替掉假 202）；修流式悬挂消息 + 消费 usage |
| **11** | 观测 / eval 进 CI / **pgvector 迁移** / 安全 | Langfuse（云免费档）tracing、eval 进 CI、**Chroma→pgvector 用 W7 eval 集回归**、限流降级、prompt 注入防护 | pgvector 从 W12 移入；滑窗移出；自托管 Langfuse 降选做 |
| **12** | 异步队列 + 部署上线 | ARQ+Redis 替换 BackgroundTasks、Docker/compose（统一 PG17/pgvector:pg17）、HTTPS+Nginx SSE 反代、CI、**公网部署 + 2–3 真人试用** | 大幅瘦身：pgvector 已在 W11；只保上线必需项；压测/恢复演练降选做 |

不变的：技术选型主干（Python 3.12 + uv / FastAPI / Pydantic v2 / SQLAlchemy 2 + Alembic /
裸 SDK→LangGraph / Chroma→pgvector / ARQ / SSE / React+Vite+JS(JSX)）、每周七段文档结构、
60% 写码 / 25% 文档笔记 / 15% 自测复盘的节奏。

---

## 三、已在代码中落地的债务修复（2026-10-22，55 测试全过）

1. `学习文档/week7-rag-engineering.md`：rank-bm24 → rank-bm25（3 处，含正确 import/类名）。
2. `knowledge-copilot/tests/conftest.py`：每个 SQLite 连接开启 `PRAGMA foreign_keys=ON`。
3. `knowledge-copilot/tests/test_db_constraints.py`（新增）：直连 sqlite3 验证删 user 级联删 documents。
4. `knowledge-copilot/app/core/config.py`：prod fail-fast（弱密钥 / localhost CORS 拒绝启动）。
5. `knowledge-copilot/app/main.py`：422 统一信封（`validation_error` + 字段 details）、500 兜底（`internal_error`，日志记完整异常、响应不泄漏）。
6. `knowledge-copilot/tests/test_echo.py`：422 断言改为新信封；新增 500 兜底测试（`TestClient(app, raise_server_exceptions=False)`）。
7. `knowledge-copilot/tests/test_config.py`（新增）：fail-fast 4 个用例。

测试 49 → 55，`uv run pytest` 全绿，`ruff check` 干净。

## 四、登记到后续周、本周不做的事项

- 流式悬挂消息落库 + usage 消费 → **W10**（与前端联调同批改）
- PG 版本统一 → **W12 容器化时**落地（目标版本已按第五节校准为 PG18，开发不依赖）
- 探针、结构化访问日志 → **W12**
- 压测、灾难恢复演练 → W12 选做（保上线优先）
- 多模态（图片/PDF OCR）、bge-m3/Qwen3-Embedding 升级、Langfuse 自托管 → 各周选做

---

## 五、后续校准（2026-11-27，W7 完成后）

以下三条**以本节为准**；上文表格记录的是 2026-10-22 当时的裁决，保留作决策留痕，不再回改。

| 项 | 10-22 裁决 | 现状 / 新结论 | 为什么 |
|---|---|---|---|
| PG 版本 | 统一 PG17 / `pgvector:pg17` | **统一 PostgreSQL 18 / `pgvector/pgvector:pg18`**（W12 部署前先 `docker pull` 确认 tag 可用） | 本地 compose.yml 已在跑 `postgres:18`，数据卷是 PG18 格式；降级到 17 会导致数据不兼容，所以以运行现状为准往上对齐 |
| 前端语言 | React + Vite + TS | **React 18 + Vite 7 + JavaScript(JSX)** | W7 已整体改写（移除 typescript / tsconfig / types.ts），build 简化为 `vite build`；接口形状改由后端 Pydantic + `docs/api-mapping.md` 对照 |
| DB 端口 | 5434（当时 5432 被占用） | **5432** | 占用 5432 的 `taskflow-postgres` 容器已不存在，`kc-postgres` 现监听 `0.0.0.0:5432->5432`；`.env` / `.env.example` / `config.py` 默认值 / compose.yml 全是 5432。若再冲突，compose.yml 的 ports 与 `APP_DATABASE_URL` 必须一起改 |
