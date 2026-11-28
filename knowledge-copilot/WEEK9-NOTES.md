# 第 9 周学习笔记 · LangGraph 状态图（图编排 / checkpoint / interrupt / MCP）

> 日期：2026-11-28。承接 W8 的手写工具循环，把「编排」从 `while` 换成显式状态图。
> 本周全程离线：假 LLM / 内存 saver / 临时 sqlite，零 API 费用；真实 LLM 冒烟在 W8 已做。

## 一、本周产出与验证

- **依赖定版**：`langgraph 1.2.24` / `langchain 1.5.2` / `langgraph-checkpoint-sqlite 3.1.3` /
  `langchain-mcp-adapters 0.3.2` / `fastmcp 3.4.11` / `mcp 1.30.0`（约束写在 `pyproject.toml`）。
- **状态图**：`retrieve → agent ⇄ tools → confirm` 四节点 + 条件边，`AgentState` 用
  `add_messages`（消息）与 `operator.add`（steps）两个 reducer。
- **checkpoint**：`AsyncSqliteSaver` 由 `main.py` 的 lifespan 进程级持有，落
  `./.checkpoints/graph.db`（已 gitignore）；跨请求、跨 saver 实例可 resume。
- **interrupt 审批**：删除只作为「申请」交给模型，真正写库放在暂停之后。
- **MCP 半天必修**：FastMCP 包 `search_knowledge_base`，stdio 子进程 +
  langchain-mcp-adapters 转 OpenAI 工具说明书；`owner_id` 由环境变量注入。
- **前端**：`features/graph/GraphPage.jsx`（节点时间线 / 审批卡片 / checkpoint 快照）。
- **验证**：`ruff check .` 干净；`pytest` **173 passed**（W8 的 150 + 本周 23）；
  `vite build` 通过（61 模块 / 221.81 KB JS）。新依赖没有打破 W1–W8 任何一个旧测试。

## 二、从 while 循环到状态图（本周最该记住的图）

```
                    ┌───────────────────── 条件边 ─────────────────────┐
                    │  有 tool_calls → tools      无 tool_calls → END  │
                    │  含删除申请  → confirm                          │
START → retrieve → agent                                              │
                      ↑        ↓                                       │
                      └──── tools ────┘  (ReAct 回环就在这条边) ────────┘
                               confirm --interrupt--> [暂停] --resume--> END
```

W8 的 `tool_loop.py` 是一个 `while`：过程只存在于栈帧里，请求结束就没了，也没法从中间暂停。
W9 多给的四件东西：

1. **流向是数据不是控制流**：边和节点是显式对象，可以检查、可视化、单测条件边分支；
2. **checkpoint**：每个节点边界把整个 state 存快照，进程重启后用同一 `thread_id` 从断点继续；
3. **interrupt**：把危险操作暂停成人机审批，等另一条 HTTP 请求（甚至另一个进程）resume；
4. **过程天然是事件流**：`steps` 按节点追加，W10 换 SSE 逐帧推时不用重构业务。

## 三、几个「为什么」

### 1. 为什么 db session / LLM 客户端绝不进 state

checkpoint 会在每个节点边界序列化整个 state。连接对象不可序列化、会把快照撑爆，
更关键的是 resume 时应该换成**新请求的 session**（旧的可能早关了）。
所以它们放在 `GraphDeps` 里由闭包持有：图编译很快（纯内存、每请求一次），
节点函数闭包捕获 deps，state 里只有 int / str / list / dict 这类可持久化值。

### 2. 为什么 `messages` 必须声明 `add_messages`

LangGraph 普通字段默认「后来者覆盖」。若直接用它存对话，agent 节点写一次
就会把用户消息、工具回执全冲掉。`add_messages` 是追加 reducer，还会把
我们写入的 dict 自动转成 `AIMessage` / `ToolMessage`（`arguments` 字符串被解析成 args 字典）。
代价：发模型前要用 `_to_openai_messages` 转回裸 SDK 的 dict，保证
`assistant(tool_calls)` 与 `role=tool` 成对、`tool_call_id` 对齐，否则兼容端点直接 400。

### 3. 为什么写操作必须放在 `interrupt` 之后

暂停/恢复时，**中断点之前的节点可能重跑**。若把删除写在 interrupt 前，用户还没批准
就已经删了，而且重放会再删一次。所以 confirm 节点先 `interrupt(...)`，拿到
`approved` 才调 `crud.document.delete_for_user`（先按属主查再删，天然幂等）。
被跳过的 `tool_calls` 也要补 `role=tool` 回执，否则下一轮模型看到的协议是残缺的。

### 4. 为什么 thread_id 要加用户前缀，而且必须幂等

checkpoint 的 `thread_id` 是状态主键，前端能直接指定别人的 thread 就能读/续别人的会话。
所以 `routes/graph.py` 统一加 `u{user_id}:` 前缀（等价 W4 属主隔离、W6 的 `where owner`）。
**写测试时才抓到的坑**：chat 对外回的是加了前缀的完整 key，resume / state 原样带回时
若再拼一次就变成 `u1:u1:xxx`，找不到原断点。修成幂等（已带自己前缀就不再加），
并专门加了 HTTP 集成测试钉住这条路径。

### 5. 为什么没用课程里的 `ToolNode` / `bind_tools`

那要求把工具改写成 LangChain 的 `@tool`，而我们的工具要共享同一个 `AsyncSession`
并注入 JWT 身份（W8 笔记记过并发会踩坑）。自己写 tools 节点等价于 ToolNode，
但能原样复用 W8 的 Pydantic 白名单 + `ToolContext`，**引入框架不等于重写安全边界**。

### 6. 为什么是两道熔断

`max_rounds` 是「友好」的：agent 节点自己给一句可解释的终结答案，不再请求模型；
`recursion_limit` 是最后保险：条件边真写错成死循环时 `GraphRecursionError` 会被
`GraphService` 收敛成友好结果，绝不让用户看到 500。

### 7. 为什么 retrieve 节点默认短路

W8 之后检索已经是「模型自主决定要不要查」，每轮强制预检索通常是倒退（还多一次向量计算）。
保留这个节点是为了让图结构完整、课堂上能对比开/关的效果，`prefetch` 默认 `False`，
检索失败只记一步降级文案，不阻断整轮问答。

## 四、照抄旧教程会崩的地方（实测 1.2.x / adapters 0.3.x）

| 坑 | 旧写法 / 课程示例 | 本周实测 |
|---|---|---|
| 异步 saver 路径 | `langgraph.checkpoint.sqlite.SqliteSaver`（同步） | `langgraph.checkpoint.sqlite.aio.AsyncSqliteSaver`；`from_conn_string` 是 asynccontextmanager，连接要整个进程生命周期持有 |
| MCP 版本冲突 | 直接 `uv add` 取最新 | `langchain-mcp-adapters 0.3.1` 缺 `mcp<2` 上界，被 fastmcp 4.x 顶到 `mcp 2.3.0` 后 `RequestContext` 导入直接崩；锁到 `adapters>=0.3.2` + `fastmcp>=3.4.9,<4` + `mcp>=1.24,<2` |
| MCP 客户端上下文 | `async with MultiServerMCPClient(...) as c` | 0.3.x **不支持** `async with`，正确是 `client = MultiServerMCPClient(...); tools = await client.get_tools()` |
| 工具参数 schema | `t.args_schema.model_json_schema()` | adapters 0.3.x 直接给 **dict**（JSON Schema），要兼容 dict / Pydantic 模型 / `t.args` 三种 |
| `interrupt` 的返回 | 以为会抛异常 | `ainvoke` 照常返回 state，只是多一个 `__interrupt__: [Interrupt(value=...)]`；判断暂停要看这个键 |
| 工具消息转换 | dict 原样往返 | `add_messages` 会把 dict 变成 `AIMessage/ToolMessage`，`args` 从 JSON 字符串变字典，发模型前必须转回并 `json.dumps` |

另外 `Command(resume=...)` 用**另一个 saver 实例**打开同一个 db 文件仍能恢复暂停点——
测试里专门验证了这一点，这就是 checkpoint 相对"进程内变量"的价值。

## 五、MCP 半天必修：协议不改安全模型

- **server**（`services/mcp_kb.py` + `scripts/week9_mcp_server.py`）：
  `@server.tool` ≈ W8 的 Pydantic 说明书。`owner_id` 从 `KC_OWNER_ID` 环境变量读，
  **工具签名里根本没有它**，模型或提示注入都无法指定查谁的库。
- **client**（`load_kb_tool_specs`）：以 stdio 拉起子进程，adapters 把工具转成
  OpenAI 兼容的 `tools` 说明书；`env` 里的 `PYTHONPATH` 让子进程能 import `app.*`。
- **stdio 的硬约束**：stdout 是 JSON-RPC 通道，服务里绝不能 `print` 调试信息，日志要写 stderr。
- **没接真实检索**：独立进程没有 FastAPI 请求的 db session，本周用演示语料跑通协议。
  生产要么在 server 内按 owner 自建只读连接，要么把检索换成只读 HTTP 接口。
- `scripts/week9_mcp_demo.py` 演示两条路径：内存 Client 直调（不起子进程）与 stdio 工具发现。

## 六、审批时序（HTTP 视角）

1. `POST /graph/chat` → 跑到 confirm 节点，`interrupt` 写 checkpoint 并暂停；
2. 响应 `status=interrupted` + `interrupt.{title,action}` + 完整 `thread_id`；
3. 前端展示审批卡片（此时**什么都没删**）；`GET /graph/state/{tid}` 可见 `next=["confirm"]`；
4. 用户点批准/拒绝 → `POST /graph/resume {thread_id, decision}`；
5. 服务端先查快照确认确实停在 confirm（否则 400 `no_pending_interrupt`），
   再用**新请求的新 db session** `Command(resume=...)` 从断点继续；
6. 批准后按 JWT 身份执行删除，补 `role=tool` 回执，图到 END，返回 `status=done`。

模型参数里塞 `user_id=999` / `role=admin` 无效：动作只解析 `doc_id`/`reason`，
删除用的 owner 来自 `deps.ctx.user.id`。单测和 HTTP 集成测试都覆盖了这条注入路径。

## 七、本周没做 / 留给后面

- **真实 LLM 的图编排冒烟**：本周全假 LLM；W8 已验证火山 Coding Plan 的 tools 能力，
  真实 key 下图的多轮工具行为仍是留白，等用户在场再补。
- MCP 接真实 W7 混合检索 → W11（用 eval 集做回归）。
- SSE 逐帧推 steps → W10（`steps` 已按节点记录，事件协议里 `interrupt` 帧正好对应本周暂停）。
- 多工具并发 → W12（需拆独立只读 session 才能安全 `gather`）。
- checkpoint 目前是本地 SQLite 文件，多副本部署要换 Postgres saver → W12。
- Langfuse tracing / eval 进 CI → W11。

## 八、文件清单

| 新增 | 作用 |
|---|---|
| `app/services/graph_state.py` | AgentState + initial_state（两个 reducer） |
| `app/services/graph_agent.py` | 四节点 / 条件边 / GraphService / 两道熔断 / 结果收敛 |
| `app/services/mcp_kb.py` | FastMCP server + 内存调用 + stdio 工具说明书 |
| `app/api/routes/graph.py` | chat / resume / state 三接口 + thread 用户隔离（幂等前缀） |
| `scripts/week9_mcp_server.py` / `week9_mcp_demo.py` | MCP stdio 服务入口 / 往返演示 |
| `tests/test_graph_agent.py` / `test_graph_routes.py` / `test_mcp_kb.py` | 23 个离线测试 |

改动：`main.py`（lifespan 注入 saver）、`core/config.py`（`graph_checkpoint_db`）、
`schemas.py`（Graph* 契约）、`api/routes/__init__.py`、`pyproject.toml` / `uv.lock`、
根 `.gitignore`（`.checkpoints/`）。前端新增 `src/api/graph.js` + `src/features/graph/`，
并同步 `App.jsx` / `AppLayout.jsx` / `DashboardPage.jsx`。
