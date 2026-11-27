# 前端 → AI 全栈（Python 方向）· 12 周成长计划

> 读者画像：**只有前端经验**（React/Vue/JS/TS），没系统做过后端（没用过 Node 后端框架、没写过 SQL、没做过鉴权和部署）。
> Python 已能写简单脚本（有 uv、3.x 环境），跑过 FastAPI 模板加过接口，但**不了解背后的后端概念**。
>
> 所以这套计划会把两件事都做扎实：
> 1. 第 1-4 周，用你熟悉的前端心智做跳板，**从零补后端工程地基**（HTTP、数据库、SQL、ORM、认证、鉴权、分层）——不假设你写过服务端；
> 2. 第 5-12 周，进入真正的新领域 **AI 应用工程**（LLM 接口、RAG 检索、工具调用、Agent、流式、评估、部署），这是"AI 全栈"的护城河。

---

## 一句话目标

> 12 周后，能独立从 0 设计、开发、部署一个**生产可用的 LLM 应用**：
> FastAPI 后端 + React 前端 + 关系数据库 + RAG 知识库 + 工具调用 Agent，
> 带流式输出、登录鉴权、可观测、质量评估、容器化部署，并能讲清每个选型的"为什么"。

---

## 主线项目：`knowledge-copilot`（知识副驾）

一个"喂文档就能问答"的 AI 应用，每周往上长一层，12 周后长成完整产品。

```
周1  Python + FastAPI 起步：环境、类型、async、第一个接口、Swagger
周2  HTTP/REST 与后端地基：状态码、分层、参数、错误、配置、日志、CORS
周3  关系数据库 + SQL 从零：Postgres、表/行/键、SELECT/JOIN/索引、事务
周4  ORM 建模与认证授权：SQLAlchemy、Alembic 迁移、密码哈希、JWT、登录、权限
周5  第一个 LLM 接口：裸调 DeepSeek、messages、token、多轮记忆、流式、结构化输出
周6  Embedding 与最小 RAG：文档切块→向量化→相似度检索→基于文档回答
周7  RAG 工程化：混合检索(rank-bm25+向量 RRF)、重排、引用溯源、eval 基线
周8  Function Calling：让模型调用真实函数/工具 + 最小对话滑窗
周9  LangGraph 生产级 Agent：状态图、checkpoint、危险操作人机审批 + MCP 工具(半天)
周10 流式 SSE + React 全栈联调：打字机、中断、上传、引用高亮、确认卡片 + BackgroundTasks 真异步
周11 可观测、eval 进 CI、pgvector 迁移、成本与安全：tracing、限流降级、prompt 注入防护
周12 ARQ 队列、部署与上线：Docker、CI/CD、HTTPS+SSE 反代、公网部署、真人试用
```

> **2026-10-22 计划微调（W5 后双专家评审，已采纳）**：W12 原容量约三周，已把 pgvector 迁到 W11、
> 滑窗前移 W8、MCP 加入 W9、W10 用 BackgroundTasks 消除"假异步"、W12 只保上线必需项；
> 另修复 week7 不存在的 rank-bm24 包（正确为 rank-bm25）。完整裁决见
> [PLAN-ADJUSTMENT-2026-10-22.md](./PLAN-ADJUSTMENT-2026-10-22.md)。
> **2026-11-27 后续校准**：PG 版本统一 18、前端改 JS/JSX、DB 端口统一 5432，见该文档「五、后续校准」。
> 北极星：**W12 末有公网可访问、2–3 个真人用过的成品；完成且上线 > 清单全勾。**

**为什么选 RAG 知识库而不是"聊天机器人"**：它天然串起 AI 全栈的每一块——文件处理、数据库、Embedding、向量检索、LLM 编排、流式、评估，
而且对前端有足够的 UI 深度（上传、分块、引用、流式），是面试和上岗最通用的 AI 产品形态。

> 第 1 周的项目骨架已经搭好并跑通：`../knowledge-copilot/`（health/echo + 配置 + 统一错误 + 8 个测试）。
> 本计划让你**先读懂它每一行，再逐周扩展**。

---

## 技术选型（2026 年当下，兼顾国内网络）

| 层 | 选型 | 为什么 |
|---|---|---|
| 语言/包管理 | Python **3.12** + **uv** | 不用最新 3.14：部分 AI/数据库库的预编译包还没跟上。uv 一个工具替代 pip+venv+poetry，类比你熟悉的包管理器但更快 |
| Web 框架 | **FastAPI** + Uvicorn | Python 最流行、带自动接口文档；和 Pydantic 深度绑定 |
| 数据校验 | **Pydantic v2** | 类比前端的 Zod，但它同时校验 HTTP 入参**和** LLM 出参，是 AI 栈核心 |
| 关系数据库 | **PostgreSQL 18** | 最主流开源关系库；周 3 先用零安装的 SQLite 入门 SQL，再切 Postgres。主线 `compose.yml` 固定 `postgres:18`（周 3 练习示例里的 PG16 只是教学快照） |
| ORM / 迁移 | **SQLAlchemy 2** + **Alembic** | ORM 让你用 Python 对象操作数据库；Alembic 管理表结构版本 |
| LLM 调用 | 先裸 **OpenAI SDK**（连 DeepSeek 兼容端点），周 9 再上 LangGraph | **先懂原理再用框架**，避免变成看不懂 HTTP 的调包侠 |
| Embedding | 本地 `bge-small-zh` 或国产 embedding API | 不依赖海外服务，国内可跑 |
| 向量库 | 周 6 用 **Chroma**（嵌入式零运维）→ 周 11 迁 **pgvector**（用 W7 eval 集回归） | 先少一个组件跑通，迁移时质量有评估兜底 |
| Agent 编排 | **LangGraph 1.x**（2025-10 已 1.0 稳定） | 有状态、可恢复、人机回路，生产级默认 |
| 流式 | **SSE**（Server-Sent Events） | LLM 流式首选，比 WebSocket 简单，周 10 讲透 |
| 异步任务 | **ARQ**（Redis） | 文档 embedding 这种慢活丢后台，类比"任务队列" |
| 可观测/评估 | **Langfuse**（开源自托管）+ 自建 eval 集 | 看得见每次 AI 调用、能量化答得好不好 |
| 部署 | Docker + compose + 一台云 VPS | 行业通用，周 12 从零讲 |
| 前端 | **React 18 + Vite 7 + JavaScript(JSX)** | 你的主场，周 10 重点在 SSE 接入而非重学 React。W7 已由 TS 改写为 JS/JSX：零 UI 库、零 HTTP 库，接口形状以后端 Pydantic + `knowledge-copilot-web/docs/api-mapping.md` 为唯一事实来源 |

> **国内网络提示**：`raw.githubusercontent.com`、部分 HuggingFace 域名直连受限。
> 模型走 DeepSeek/火山/智谱等国内端点；embedding 设 `HF_ENDPOINT=https://hf-mirror.com`；Docker 配国内镜像。具体坑写在对应周。

---

## 每周节奏（建议在职 10-12 小时/周）

- **60% 时间写代码**：本周项目增量必须真的跑起来（你偏好边做边学）
- **25% 读文档 + 写笔记**：在项目里写 `WEEKn-NOTES.md` 记录真机踩坑
- **15% 自测 + 复盘**：每篇文末有自测题，**能讲清"为什么"再进下一周**

每篇周文档固定七段：
1. **本周目标**（checkbox 交付物）
2. **概念对照**（前端/JS → Python/后端，用你已有的心智理解新东西）
3. **核心知识**（从零讲，只讲本周必需的，附官方文档）
4. **练习清单**（在主线项目真做，可勾）
5. **常见坑**（每条是"规则 + 机制原因"）
6. **自测题**（答不上来别进下一周）
7. **拓展阅读**（上岗后按需，不阻塞主线）

---

## 阅读顺序

### 阶段一 · 后端地基（周 1-4，前端从没系统接触过的部分）

| 周 | 主题 | 一句话目标 | 文档 |
|---|---|---|---|
| 1 | Python + FastAPI 起步 | 用前端心智理解 Python 工程写法，跑起第一个带校验的接口 | [week1-python-fastapi.md](./week1-python-fastapi.md) |
| 2 | HTTP/REST 与后端分层 | 搞懂服务端如何收请求、状态码、REST、分层、配置、CORS、日志 | [week2-http-rest-layering.md](./week2-http-rest-layering.md) |
| 3 | 关系数据库 + SQL 从零 | 表/行/主键/外键/范式，SELECT/WHERE/JOIN/GROUP BY/索引/事务 | [week3-sql-postgres.md](./week3-sql-postgres.md) |
| 4 | ORM、迁移、认证授权 | SQLAlchemy 建模、Alembic、密码哈希、JWT 登录、RBAC、防越权 | [week4-orm-auth.md](./week4-orm-auth.md) |

### 阶段二 · AI 核心（周 5-9）

| 周 | 主题 | 一句话目标 | 文档 |
|---|---|---|---|
| 5 | 第一个 LLM 接口 | 裸 OpenAI SDK 调 DeepSeek：对话、多轮、流式、结构化输出 | [week5-first-llm-api.md](./week5-first-llm-api.md) |
| 6 | Embedding 与最小 RAG | 文档切块→向量化→相似度检索，跑通"基于我的文档回答" | [week6-embeddings-rag.md](./week6-embeddings-rag.md) |
| 7 | RAG 工程化 | 混合检索、重排、查询改写、引用溯源、用评估量化命中率 | [week7-rag-engineering.md](./week7-rag-engineering.md) |
| 8 | Function Calling | 让模型决定调哪个函数/工具，手写完整工具循环；＋最小对话滑窗 | [week8-function-calling.md](./week8-function-calling.md) |
| 9 | LangGraph 生产级 Agent | 状态图、多步、checkpoint 持久化、人机审批回路；＋MCP 工具接入（半天必修） | [week9-langgraph-agent.md](./week9-langgraph-agent.md) |

### 阶段三 · 全栈产品化与上线（周 10-12）

| 周 | 主题 | 一句话目标 | 文档 |
|---|---|---|---|
| 10 | 流式 SSE + React | 打字机、中断重连、上传、引用高亮 UI；＋BackgroundTasks 真异步闭环 | [week10-streaming-react.md](./week10-streaming-react.md) |
| 11 | 可观测/评估/pgvector/安全 | Langfuse tracing、eval 进 CI、Chroma→pgvector 迁移回归、限流降级、注入防护 | [week11-observability-eval.md](./week11-observability-eval.md) |
| 12 | ARQ、部署、上线 | ARQ 队列替换后台任务、Docker、CI/CD、HTTPS+SSE 反代、公网部署与真人试用 | [week12-deploy-production.md](./week12-deploy-production.md) |

---

## 能力主线（12 周后你应该具备的）

```
后端地基：HTTP/REST、分层架构、配置与密钥、日志、CORS、错误处理
数据：    关系建模、写 SQL、索引、事务、ORM、迁移、分页、N+1
安全：    密码哈希、JWT 会话、认证 vs 授权、RBAC、防越权(IDOR)、限流
异步：    asyncio 事件循环、后台任务队列、为什么慢 IO 要异步
AI 核心：LLM API 原理、prompt 工程、结构化输出、token 与成本
RAG：    Embedding、向量检索、切块、混合检索、重排、引用、质量评估
Agent：  Function Calling、工具设计、LangGraph 状态机、人机回路
全栈：   SSE 流式、React 联调、文件上传、加载/中断状态
上生产： tracing+eval、限流降级、缓存、Docker、CI/CD、压测、备份
```

## 前端 → 后端 心智切换（全程反复对照，先有个印象）

| 你熟悉的前端思维 | 后端要建立的思维 |
|---|---|
| 渲染、交互、像素 | 数据建模、一致性、约束 |
| 代码跑在用户浏览器，出 bug 刷新就好 | 跑在你自己的服务器；写错数据是**永久**的（要迁移、回滚） |
| localStorage 随便存 | 数据要持久化到数据库，要考虑并发、权限 |
| 信任用户输入（前端校验为体验） | **零信任**：服务端必须重新校验一切（前端校验可被绕过） |
| 优化首屏、重渲染 | 优化 SQL、索引、N+1、接口延迟 |
| fetch 调别人的接口 | 你自己写接口给别人调：状态码、路由、鉴权、错误格式 |
| npm 拼页面 | npm/pip + 运维（数据库、Docker、日志、监控、备份） |
| 状态保存在内存/Redux | 服务重启状态不能丢：要落库；要理解会话与无状态 |
| Promise / async await 调接口 | 同一个 async await，但背后是单线程事件循环，慢 IO 别阻塞 |

> 前端经验是**巨大杠杆**不是包袱：你已经懂 async/await、类型、组件化、Zod 式校验、HTTP 调用、构建部署——
> 这套计划反复从这些点搭桥到后端和 AI，而不是把你当纯小白。
