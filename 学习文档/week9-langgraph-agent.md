# 第 9 周 · LangGraph：生产级 Agent 编排

> 上周手写的工具循环能跑，但真实需求很快超出它：多步任务有分支、有失败重试、中途要等人审批、进程崩了要从断点恢复、还要能观察每一步。
> LangGraph 把这些从"藏在 while 循环里的命令式代码"变成**显式的状态图 + 检查点（checkpoint）**。LangGraph 1.x 已于 2025-10 稳定，是 2026 年有状态 Agent 的主流生产选择。
> 交付物：把 copilot 升级为图编排 Agent——检索/模型/工具是节点，带条件分支、checkpoint 持久化、一个"危险操作等人确认"的人机回路，并能流式吐出执行过程。

---

## 1. 本周目标

- [ ] 理解为什么需要图：从隐式 while 循环到显式状态机
- [ ] 掌握 LangGraph 核心原语：State、Node、Edge、条件边、reducer、compile、invoke/astream
- [ ] 用 checkpointer 持久化执行状态：暂停、恢复、重放
- [ ] human-in-the-loop：`interrupt` 中断、审批后用 `Command(resume=...)` 继续
- [ ] 把周 7 的 RAG 检索做成检索节点、周 8 的工具接成工具节点，组成 ReAct 循环
- [ ] 流式输出图事件（节点进度 + token），为周 10 前端准备事件协议
- [ ] 节点级重试/超时/兜底；递归上限保护
- [ ] 建立选型判断力：LangGraph / LlamaIndex / PydanticAI / 裸 SDK 分别什么时候用

---

## 2. 概念对照（前端视角）

| 你熟悉的 | LangGraph 对应 |
|---|---|
| Redux/ zustand：一个全局 store + 纯函数改状态 | **State** 是流过全图的数据；**Node** 是接收 state、返回"状态更新"的纯函数式步骤 |
| reducer 决定状态如何合并（替换/追加） | LangGraph reducer 决定同一字段被多个节点更新时怎么合（消息用 `add_messages` 追加） |
| 前端路由表 / switch：根据状态去不同页面 | **条件边（conditional edge）**：根据当前 state 决定下一节点 |
| 可时间旅行调试（Redux devtools 回放 action） | **checkpoint**：每一步后存状态快照，可暂停/恢复/回放到任一节点 |
| 长流程拆成多个异步步骤 | 图就是多步工作流：节点做事、边决定流向，可含循环（ReAct） |
| 用户确认弹窗阻断流程，确认后继续 | **interrupt**：把图暂停在某节点等人决策，状态持久化，事后 resume |
| useEffect 清理 / 进程重启内存全丢 | 内存状态重启即丢；checkpoint 放 SQLite/Postgres 才能跨进程恢复 |

> 为什么不用 `while` 循环就好？循环里"现在在哪一步、能不能恢复、怎么插人工、失败从哪重试"全藏在命令式代码里；
> 图把这些**变成显式数据结构**，于是可以持久化、可视化、重放、插审批。这是"脚本能跑"和"系统可运维"的区别。

---

## 3. 核心知识（从零讲）

### 3.1 安装

```bash
uv add langgraph langchain langchain-openai
uv add langgraph-checkpoint-sqlite   # 本地持久化；生产换 PostgresSaver
```
LangChain 是组件生态（消息类型、工具封装、模型适配），LangGraph 是运行时（状态图）。本周主要用 LangGraph 的图 API，模型仍可直接用你周 5 封装的 openai 客户端或 langchain-openai。

### 3.2 State：先想清楚"在流程里流动的数据"

```python
from typing import TypedDict, Annotated
from langgraph.graph.message import add_messages

class AgentState(TypedDict):
    messages: Annotated[list, add_messages]  # 对话消息；reducer=追加
    user_id: int                             # 属主身份（服务端注入，不信任模型）
    context: list[str]                       # 检索到的片段
    pending_action: dict | None              # 待审批的危险动作
```
- **State 设计是本周真正的工程点**：图结构返工多半因为 state 没想清。
- 普通字段默认被节点返回值**覆盖**；`Annotated[list, add_messages]` 指定 reducer 为"追加消息"，多节点写它也不会互相冲掉。
- 别把整篇文档原文长期堆在 state（checkpoint 会膨胀）：用完只保留 id/摘要/必要片段。

### 3.3 Node：每个节点是"读 state → 返回状态更新"的函数

```python
from langchain_core.messages import SystemMessage

def retrieval_node(state: AgentState) -> dict:
    question = state["messages"][-1]["content"]
    chunks = search_knowledge(question, owner_id=state["user_id"], top_k=4)
    return {"context": [c for c, _ in chunks]}     # 只返回要更新的字段

def agent_node(state: AgentState) -> dict:
    system = SystemMessage(content=RAG_SYSTEM.format(context="\n".join(state["context"])))
    response = model.invoke([system, *state["messages"]])   # langchain 模型；工具绑定见 3.5
    return {"messages": [response]}

def tools_node(state: AgentState) -> dict:
    # 执行最后一条 assistant 消息里的 tool_calls（LangGraph 有现成 ToolNode 可直接用）
    ...
```
要点：
- 节点**返回一个 dict**，LangGraph 用它按 reducer 合并进 state，而不是你手动去改全局变量。
- 节点尽量"做一步、返回更新"，和 reducer 纯函数思想一致，便于重放。

### 3.4 Edge 与条件边：组装图

```python
from langgraph.graph import StateGraph, START, END

def route_after_agent(state: AgentState) -> str:
    last = state["messages"][-1]
    return "tools" if getattr(last, "tool_calls", None) else END

g = StateGraph(AgentState)
g.add_node("retrieve", retrieval_node)
g.add_node("agent", agent_node)
g.add_node("tools", tools_node)

g.add_edge(START, "retrieve")          # 入口先进检索
g.add_edge("retrieve", "agent")
g.add_conditional_edges("agent", route_after_agent, {"tools": "tools", END: END})
g.add_edge("tools", "agent")           # 工具执行完回到 agent —— 形成 ReAct 循环
```
- 普通边 = 固定下一步；**条件边 = 路由器**，返回值映射到下一节点名或 `END`。
- `tools → agent → (可能再 tools)` 就是上周手写 while 循环的图版本，但流向是显式、可检查、可持久化的。

### 3.5 绑定工具与执行节点

用 LangChain 工具封装（或直接用 LangGraph 的 `ToolNode`）：
```python
from langchain_core.tools import tool
from langgraph.prebuilt import ToolNode

@tool
def calculator(expression: str) -> str:
    """计算一个数学表达式，例如 234*567。需要精确算术时使用。"""
    ...

@tool
def search_knowledge_base(query: str) -> str:   # user_id 通过运行时配置/闭包注入，不作为模型参数
    """检索当前用户的私有知识库。涉及公司/私有资料问题时使用。"""
    ...

tools = [calculator, search_knowledge_base]
model_with_tools = model.bind_tools(tools)
g.add_node("tools", ToolNode(tools))
```
> docstring 就是周 8 说的工具 description；参数类型注解就是 schema。周 8 的安全规则原样适用：身份从配置注入、参数经过模型生成仍要在工具内部鉴权校验。

### 3.6 compile 与 checkpointer：让执行可暂停/恢复

```python
from langgraph.checkpoint.sqlite import SqliteSaver

with SqliteSaver.from_conn_string("checkpoints.db") as checkpointer:
    app = g.compile(checkpointer=checkpointer)
    config = {"configurable": {"thread_id": f"user-{uid}-conv-{cid}"}}

    result = app.invoke(
        {"messages": [{"role": "user", "content": "..."}], "user_id": uid},
        config=config,
    )
```
- **`thread_id` 是状态身份**：同一会话用同一 thread，图会带上该会话的历史与检查点；不同用户/会话必须严格隔离（等价于周 4 的属主隔离、周 6 的向量 where owner）。
- **checkpoint** 在每个节点边界自动存 state 快照：进程中断/重启后，用同一 thread_id 继续即可从最后快照恢复，而不是从头再来。
- 开发用内存/SQLite saver；**生产用 PostgresSaver**（和周 4 的业务库同一套 Postgres，少一个组件）。内存 checkpointer 重启全丢，不能上线。

### 3.7 Human-in-the-loop：危险动作等人确认

```python
from langgraph.types import interrupt, Command

def delete_document_node(state: AgentState) -> dict:
    action = state["pending_action"]
    # 在这一步暂停，把待确认信息抛给外部；状态已持久化，可跨进程等待
    decision = interrupt({
        "type": "confirm",
        "title": f"确认删除文档 {action['doc_id']}？此操作不可撤销",
        "action": action,
    })
    if decision != "approved":
        return {"messages": [{"role": "assistant", "content": "已取消删除。"}]}

    delete_doc(action["doc_id"], owner_id=state["user_id"])   # 服务端再次校验属主
    return {"messages": [{"role": "assistant", "content": "文档已删除。"}]}
```
审批端（另一个 HTTP 请求，可能在很久以后、在服务重启之后）：
```python
app.invoke(Command(resume="approved"), config=config)   # 必须同一个 thread_id
```
- 暂停期间整个状态在 checkpoint 里等待，不占进程内存——这是手写 while 最难做、LangGraph 白送的能力。
- 前端周 10 会收到一个"需要确认"事件并渲染确认/取消卡片。
- 注意**幂等**：checkpoint 重放可能导致节点重跑，有副作用的操作要能安全重复（如先查状态再删），并尽量放在 interrupt 确认之后执行。

### 3.8 流式：节点事件 + token，都能吐

```python
async for event in app.astream(
    {"messages": [{"role": "user", "content": question}], "user_id": uid},
    config=config,
    stream_mode=["updates", "messages"],   # updates=节点切换；messages=模型 token
):
    ...   # 周 10 会把它们映射成 SSE 事件：tool / token / interrupt / done
```
这让前端既能显示"正在检索知识库…""正在调用计算器…"，又能逐字显示答案——把 Agent 从黑盒变成可观察过程。

### 3.9 可靠性与边界

- **递归上限**：`app.invoke(..., config={"recursion_limit": 12})`，防止图在条件边里死循环烧钱（等价周 8 MAX_ITERATIONS）。
- 节点级重试/超时：对模型节点包指数退避重试，只对 429/5xx/超时，不对参数错误重试；主模型失败可路由到备用模型节点（fallback）。
- 错误节点：把异常转成 state 里的错误信息，让 agent 能向用户解释失败，而不是让整个请求 500。
- 副作用与重放：interrupt 之后再执行写操作；写操作幂等。

### 3.10 框架选型判断（面试/上岗高频）

- **裸 SDK（你周 5/8 做的）**：单轮或简单工具调用，需求线性，最清晰、依赖最少。
- **LangGraph（本周）**：需要显式状态、分支/循环、可恢复执行、人机审批、长流程、可视化与回放——复杂 Agent 的默认选择。
- **LlamaIndex**：核心难题是文档解析/索引/检索质量时，用它做强检索层；编排仍可交给 LangGraph（生产常见 LlamaIndex 检索 + LangGraph 编排的组合）。
- **PydanticAI**：偏好 FastAPI 式强类型、Agent 逻辑直接、重视类型安全输出；生态比 LangChain 小。
- **OpenAI Agents SDK**：轻量 handoff 链、第一方 tracing，多模型用 LiteLLM 适配。
- 原则：**先用裸 SDK 理解机制（你已经做了），再按复杂度选框架**；简单问题上图只会增加样板和学习成本。

---

## 4. 练习清单

- [ ] 画一张你 Agent 的节点/边/state 草图（纸上或 mermaid），说清一次请求可能走的路径
- [ ] 用 StateGraph 重写周 8 工具 Agent：retrieve → agent →(条件)→ tools → agent
- [ ] 用 `add_messages` reducer，打印每步 state，验证消息是追加而非覆盖
- [ ] 接 SqliteSaver：运行中 Ctrl+C 杀掉进程，用同一 thread_id 重新 invoke，验证从快照恢复
- [ ] 实现 `delete_document` 危险节点 + interrupt；用两次独立的脚本调用模拟"发起→暂停→（重启进程）→审批 resume→执行"
- [ ] 用 `astream(stream_mode=["updates","messages"])` 同时打印节点名和 token，作为周 10 SSE 协议的后端数据源
- [ ] 给 agent 节点加一次重试 + 一个 fallback 模型节点，手动制造 429 观察恢复/降级
- [ ] 配置 recursion_limit 并构造一个会诱导循环的输入，验证被熔断
- [ ] 故意用错误 thread_id resume，观察"找不到暂停点"，理解 thread 隔离
- [ ] （选做）用 PydanticAI 或 OpenAI Agents SDK 重写同一个简单工具 Agent，写三行对比感受
- [ ] 写 `WEEK9-NOTES.md`：state 设计、checkpoint 恢复、interrupt 时序各记录一次真机观察

---

## 5. 常见坑（规则 + 原因）

1. **没想清 state 就开始画图**——反复推倒重来。原因：节点和边都围绕 state 转。先定字段和 reducer，再画节点。
2. **消息字段忘了用 add_messages**——后一个节点把前一个节点的消息覆盖掉。原因：默认 reducer 是覆盖。对话历史这类"只增"字段必须用追加 reducer。
3. **checkpointer 用内存版部署**——重启状态全丢，interrupt 无法跨进程。原因：内存不持久。生产换 PostgresSaver/SqliteSaver。
4. **thread_id 不隔离或每次随机生成**——用户串状态，或恢复不了暂停点。原因：thread 是状态主键。按 user+conversation 稳定生成，resume 必须复用同一 config。
5. **条件边返回值和映射表对不上**——静默走错分支或报错。原因：路由 key 必须与 add_conditional_edges 的映射一致，结束要显式返回 END。
6. **在 interrupt 之前就做删除/外发**——暂停被放弃或重放时产生错误副作用。原因：interrupt 只保证之后可等待，之前的代码已经执行。写操作放到审批通过之后，并保证幂等。
7. **把大块文档/中间产物永久堆在 state**——checkpoint 膨胀、变慢。原因：每个节点边界都全量存快照。只留必要字段和引用。
8. **不设 recursion_limit**——条件边形成意外循环时烧 token 到爆。原因：Agent 路径是概率性的。设置上限并给出友好终止。
9. **图里重新引入"可信身份"**——通过模型参数取 user_id 开工具。原因：图编排不改变安全模型。身份由服务端写入 state/工具配置。
10. **简单线性任务强上 LangGraph**——代码更难懂、依赖更重。原因：框架复杂度要匹配问题复杂度。单工具一轮调用，裸 SDK 更合适。

---

## 6. 自测题（能讲清再进第 10 周）

1. 相比周 8 的手写 while 工具循环，"状态图 + checkpoint"额外解决了哪些生产问题？
2. State、Node、Edge、条件边、reducer 各是什么？节点返回的 dict 如何改变 state？
3. 不给 messages 指定 `add_messages` 会发生什么？哪些字段适合覆盖、哪些适合追加？
4. checkpoint 存在哪里、解决什么问题？为什么 thread_id 是隔离与恢复的关键？
5. 画出 `retrieve → agent ⇄ tools → end` 这张图，并指出哪条是条件边、循环在哪里形成。
6. interrupt 之后，为什么换一个进程、过很久还能 resume？前后两次 invoke 靠什么关联？
7. 为什么有副作用的节点要考虑幂等？checkpoint 重放如何导致重复执行？
8. `stream_mode` 的 updates 和 messages 分别给前端提供什么信息？
9. recursion_limit 防的是什么？除了它，生产图还需要哪些可靠性手段？
10. 什么场景你会选裸 SDK / LangGraph / LlamaIndex / PydanticAI？给出判断依据，而不是背定义。

---

## 7. 拓展阅读（不阻塞主线）

- LangGraph 官方教程（Low-level API、Persistence、Human-in-the-loop、Multi-agent）：https://langchain-ai.github.io/langgraph/
- LangChain 1.x 概念：Messages、Tools、bind_tools、Model abstraction
- LangGraph 检查点存储：PostgresSaver / SqliteSaver 文档
- ReAct 论文与 ReAct agent 模式（图为什么长这样）
- MCP（Model Context Protocol）：工具/资源标准化接入，Agent 工具生态方向
- 选型背景：2026 agent framework 对比（Braintrust、Uvik 等），观点可参考但要结合自己的复杂度判断

> 下一周回到你的主场：[week10-streaming-react.md](./week10-streaming-react.md) —— SSE 流式 + React，把图执行过程变成好用的产品界面。
